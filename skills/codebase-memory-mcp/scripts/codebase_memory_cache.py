#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import errno
import hashlib
import json
import math
import os
import pathlib
import secrets
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Callable
from contextlib import closing
from functools import partial
from typing import Any


SCHEMA_VERSION = 2
GIT_TIMEOUT_SECONDS = 30
LSOF_ARGV_BUDGET = 128 * 1024
LSOF_PATH = "/usr/sbin/lsof"
LSOF_TIMEOUT_SECONDS = 300
LSOF_TIMEOUT_MIN_SECONDS = 30
LSOF_TIMEOUT_MAX_SECONDS = 900
DELETE_BATCH_MAX_CANDIDATES = 8
DELETE_BATCH_TIMEOUT_SECONDS = 600
PROJECT_PAGE_SIZE = 100
PROJECT_MAX_PAGES = 1000
CBM_0121_NONPROJECT_DATABASES = {"_config.db", "_cross_repo.db", "activity.db"}
HOST_BLOCKING_REASONS = {
    "canonical_clone_not_full",
    "empty_root",
    "live_root_unmapped",
    "missing_canonical_graph",
}
RESERVED_ROOT_OPERATIONAL_PRECONDITION = (
    "reserved-root indexing prevention is deployed and legacy index/server "
    "surfaces are quiescent"
)


class SafetyError(RuntimeError):
    pass


class DeleteBatchError(SafetyError):
    def __init__(
        self,
        message: str,
        *,
        report: dict[str, Any],
        expected_snapshot: list[dict[str, Any]],
        projects: list[dict[str, Any]],
    ):
        super().__init__(message)
        self.report = report
        self.expected_snapshot = expected_snapshot
        self.projects = projects


def run(
    command: list[str],
    *,
    check: bool = True,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise SafetyError(
            f"{' '.join(command[:3])}: timed out after {timeout} seconds"
        ) from error
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise SafetyError(f"{' '.join(command[:3])}: {detail}")
    return result


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in (
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    ):
        env.pop(name, None)
    return env


def git(path: pathlib.Path, *args: str) -> str:
    return run(
        ["git", "-C", str(path), *args],
        env=git_env(),
        timeout=GIT_TIMEOUT_SECONDS,
    ).stdout.strip()


def absolute_git_path(root: pathlib.Path, option: str) -> pathlib.Path:
    result = run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", option],
        check=False,
        env=git_env(),
        timeout=GIT_TIMEOUT_SECONDS,
    )
    if result.returncode == 0:
        return pathlib.Path(result.stdout.strip()).resolve()
    value = git(root, "rev-parse", option)
    path = pathlib.Path(value)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def lexical_absolute_path(path: str | os.PathLike[str]) -> pathlib.Path:
    raw = os.fspath(path)
    if "\0" in raw:
        raise SafetyError("repository path contains NUL")
    return pathlib.Path(os.path.abspath(os.path.expanduser(raw)))


def worktree_entries(root: pathlib.Path) -> list[dict[str, pathlib.Path]]:
    result = run(
        ["git", "-C", str(root), "worktree", "list", "--porcelain", "-z"],
        env=git_env(),
        timeout=GIT_TIMEOUT_SECONDS,
    )
    entries: list[dict[str, pathlib.Path]] = []
    for field in result.stdout.split("\0"):
        if field.startswith("worktree "):
            lexical = lexical_absolute_path(field.removeprefix("worktree "))
            try:
                resolved = lexical.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if resolved.is_dir():
                entries.append({"lexical": lexical, "resolved": resolved})
    return entries


def clone_health(root: pathlib.Path) -> dict[str, Any]:
    shallow = git(root, "rev-parse", "--is-shallow-repository") == "true"

    def values(pattern: str, *, boolean: bool = False) -> list[tuple[str, str]]:
        result = run(
            ["git", "-C", str(root), "config", "--null",
             *(["--type=bool"] if boolean else []), "--get-regexp", pattern],
            check=False, env=git_env(), timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.returncode == 1 and not result.stdout:
            return []
        if result.returncode != 0:
            raise SafetyError("invalid clone configuration: " + result.stderr.strip())
        if not result.stdout.endswith("\0"):
            raise SafetyError("invalid NUL-delimited clone configuration")
        records = []
        for record in result.stdout.split("\0")[:-1]:
            name, separator, value = record.partition("\n")
            if not separator or not value.strip():
                raise SafetyError(f"empty clone configuration: {name}")
            records.append((name, value))
        return records

    # Ask Git to parse booleans: a valueless key is true, an explicit empty
    # value is false. Query all remotes without reading unrelated config values.
    promisors = values(r"^remote\..*\.promisor$", boolean=True)
    partials = values(r"^(extensions\.partialclone|remote\..*\.partialclonefilter)$")
    promisor = any(value == "true" for _, value in promisors) or any(
        name == "extensions.partialclone" for name, _ in partials
    )
    partial_filter = ",".join(sorted(
        f"{name}={value}" for name, value in partials
        if name != "extensions.partialclone"
    ))
    return {
        "shallow": shallow,
        "promisor": promisor,
        "partial_filter": partial_filter,
        "full": not shallow and not promisor and not partial_filter,
    }


def resolve_repository_details(
    path: str | os.PathLike[str],
) -> dict[str, Any]:
    requested_lexical = lexical_absolute_path(path)
    if not requested_lexical.exists() or not requested_lexical.is_dir():
        raise SafetyError(
            f"repository path is missing or not a directory: {requested_lexical}"
        )
    try:
        requested = requested_lexical.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise SafetyError(
            f"cannot resolve repository path: {requested_lexical}: {error}"
        ) from error
    if git(requested, "rev-parse", "--is-inside-work-tree") != "true":
        raise SafetyError(f"not a Git worktree: {requested}")
    if git(requested, "rev-parse", "--is-bare-repository") == "true":
        raise SafetyError(f"bare repositories are not indexable: {requested}")

    root_lexical = lexical_absolute_path(
        git(requested, "rev-parse", "--show-toplevel")
    )
    root = root_lexical.resolve(strict=True)
    common_dir = absolute_git_path(root, "--git-common-dir")
    git_dir = absolute_git_path(root, "--git-dir")
    canonical = root
    canonical_lexical = root_lexical

    if git_dir != common_dir:
        owners: list[dict[str, pathlib.Path]] = []
        for entry in worktree_entries(root):
            candidate = entry["resolved"]
            try:
                candidate_root_lexical = lexical_absolute_path(
                    git(candidate, "rev-parse", "--show-toplevel")
                )
                candidate_root = candidate_root_lexical.resolve(strict=True)
                candidate_git_dir = absolute_git_path(candidate_root, "--git-dir")
                candidate_common_dir = absolute_git_path(
                    candidate_root, "--git-common-dir"
                )
            except SafetyError:
                continue
            if (
                candidate_root == candidate
                and candidate_git_dir == common_dir
                and candidate_common_dir == common_dir
            ):
                owners.append(
                    {
                        "lexical": entry["lexical"],
                        "resolved": candidate_root,
                    }
                )
        unique_owners = {
            (str(owner["lexical"]), str(owner["resolved"])): owner
            for owner in owners
        }
        owners = [unique_owners[key] for key in sorted(unique_owners)]
        if len(owners) != 1:
            raise SafetyError(
                f"cannot identify one owning checkout for Git common dir {common_dir}"
            )
        canonical_lexical = owners[0]["lexical"]
        canonical = owners[0]["resolved"]

    if not canonical.is_dir():
        raise SafetyError(f"owning checkout is missing: {canonical}")
    if git(canonical, "rev-parse", "--is-inside-work-tree") != "true":
        raise SafetyError(f"owning checkout is not a Git worktree: {canonical}")
    if absolute_git_path(canonical, "--git-common-dir") != common_dir:
        raise SafetyError(f"owning checkout changed Git common dir: {canonical}")
    if absolute_git_path(canonical, "--git-dir") != common_dir:
        raise SafetyError(f"owning checkout does not own Git common dir: {canonical}")

    return {
        "requested_lexical": requested_lexical,
        "requested": requested,
        "root_lexical": root_lexical,
        "root": root,
        "canonical_lexical": canonical_lexical,
        "canonical_root": canonical,
        "common_dir": common_dir,
        "git_dir": git_dir,
        "linked_worktree": root != canonical,
        "clone": clone_health(canonical),
    }


def public_repository_resolution(details: dict[str, Any]) -> dict[str, Any]:
    return {
        "requested": str(details["requested"]),
        "root": str(details["root"]),
        "canonical_root": str(details["canonical_root"]),
        "common_dir": str(details["common_dir"]),
        "git_dir": str(details["git_dir"]),
        "linked_worktree": details["linked_worktree"],
        "clone": details["clone"],
    }


def resolve_repository(path: str | os.PathLike[str]) -> dict[str, Any]:
    return public_repository_resolution(resolve_repository_details(path))


def path_is_within_lexical(path: pathlib.Path, prefix: pathlib.Path) -> bool:
    try:
        path.relative_to(prefix)
        return True
    except ValueError:
        return False


def reserved_boundary_matches(
    path: pathlib.Path,
    *,
    home: pathlib.Path,
    platform: str,
) -> list[dict[str, str]]:
    normalized = lexical_absolute_path(path)
    home_lexical = lexical_absolute_path(home)
    home_resolved = home_lexical.resolve(strict=False)
    prefixes = (
        home_lexical / ".codex" / "worktrees",
        home_lexical / "GIT" / "_Worktrees",
        home_resolved / ".codex" / "worktrees",
        home_resolved / "GIT" / "_Worktrees",
        pathlib.Path("/tmp"),
        pathlib.Path("/private/tmp"),
    )
    matches = [
        {
            "boundary_kind": "prefix",
            "boundary": str(prefix),
        }
        for prefix in prefixes
        if path_is_within_lexical(normalized, prefix)
    ]
    for part in normalized.parts[1:]:
        matched = (
            part.casefold() == ".worktrees"
            if platform == "darwin"
            else part == ".worktrees"
        )
        if matched:
            matches.append(
                {
                    "boundary_kind": "component",
                    "boundary": part,
                }
            )
    return sorted(matches, key=lambda item: canonical_json(item))


def reserved_index_path(
    path: pathlib.Path,
    *,
    home: pathlib.Path,
    platform: str,
) -> bool:
    return bool(
        reserved_boundary_matches(path, home=home, platform=platform)
    )


def reserved_path_evidence(
    paths: list[tuple[str, pathlib.Path]],
    *,
    home: pathlib.Path,
    platform: str,
) -> list[dict[str, str]]:
    evidence: list[dict[str, str]] = []
    for path_kind, path in paths:
        normalized = lexical_absolute_path(path)
        for match in reserved_boundary_matches(
            normalized,
            home=home,
            platform=platform,
        ):
            evidence.append(
                {
                    "path_kind": path_kind,
                    "path": str(normalized),
                    **match,
                }
            )
    return sorted(evidence, key=lambda item: canonical_json(item))


def repository_reserved_evidence(
    *,
    lexical_root: pathlib.Path,
    resolved_root: pathlib.Path,
    canonical_root: pathlib.Path,
    common_dir: pathlib.Path,
    home: pathlib.Path,
    platform: str,
) -> list[dict[str, str]]:
    return reserved_path_evidence(
        [
            ("lexical_root", lexical_root),
            ("resolved_root", resolved_root),
            ("canonical_root", canonical_root),
            ("common_dir", common_dir),
        ],
        home=home,
        platform=platform,
    )


def synthetic_index_path(path: pathlib.Path, *, home: pathlib.Path, platform: str) -> bool:
    # This is indexing policy only. Do not extend reserved-root cleanup eligibility.
    candidate = lexical_absolute_path(path)
    roots = (lexical_absolute_path(home) / "GIT/_Synthetic", home.resolve() / "GIT/_Synthetic")
    if platform == "darwin":
        candidate = pathlib.Path(str(candidate).casefold())
        roots = tuple(pathlib.Path(str(root).casefold()) for root in roots)
    return any(path_is_within_lexical(candidate, root) for root in roots)


def resolve_index_repository(
    path: str | os.PathLike[str],
    *,
    home: pathlib.Path | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    details = resolve_repository_details(path)
    home = pathlib.Path.home() if home is None else home
    platform = sys.platform if platform is None else platform
    if os.path.lexists(details["common_dir"] / "gwt-synthetic.json"):
        raise SafetyError("synthetic history cannot be indexed as an independent project")
    guarded = [
        ("owning checkout lexical path", details["canonical_lexical"]),
        ("owning checkout resolved path", details["canonical_root"]),
    ]
    if not details["linked_worktree"]:
        guarded.extend(
            [
                ("requested lexical path", details["requested_lexical"]),
                ("requested resolved path", details["requested"]),
                ("repository lexical root", details["root_lexical"]),
                ("repository resolved root", details["root"]),
            ]
        )
    for label, candidate in guarded:
        if synthetic_index_path(candidate, home=home, platform=platform):
            raise SafetyError(f"{label} is synthetic and cannot be indexed: {candidate}")
        if reserved_index_path(candidate, home=home, platform=platform):
            raise SafetyError(f"{label} is reserved for indexing: {candidate}")
    return public_repository_resolution(details)


def cbm_cache_dir(value: str | None) -> pathlib.Path:
    if value:
        return pathlib.Path(value).expanduser().resolve()
    if os.environ.get("CBM_CACHE_DIR"):
        return pathlib.Path(os.environ["CBM_CACHE_DIR"]).expanduser().resolve()
    base = pathlib.Path(os.environ.get("XDG_CACHE_HOME", pathlib.Path.home() / ".cache"))
    return (base / "codebase-memory-mcp").resolve()


def cbm_binary(value: str | None) -> str:
    candidate = value or shutil.which("codebase-memory-mcp")
    if not candidate:
        raise SafetyError("missing required command: codebase-memory-mcp")
    return candidate


def project_page(binary: str, offset: int, *, include_stats: bool) -> dict[str, Any]:
    arguments = json.dumps(
        {"format": "json", "detail": "stats" if include_stats else "identity",
         "include_details": include_stats,
         "limit": PROJECT_PAGE_SIZE, "offset": offset},
        separators=(",", ":"),
    )
    result = run([binary, "cli", "list_projects", arguments, "--json"])
    try:
        payload = json.loads(result.stdout)
        if isinstance(payload, dict) and "content" in payload:
            content = payload["content"]
            if (payload.get("isError") or not isinstance(content, list)
                    or len(content) != 1 or not isinstance(content[0], dict)
                    or content[0].get("type") != "text"
                    or not isinstance(content[0].get("text"), str)):
                raise SafetyError("list_projects returned an invalid MCP result")
            payload = json.loads(content[0]["text"])
    except json.JSONDecodeError as error:
        raise SafetyError(f"list_projects returned invalid JSON: {error}") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("projects"), list):
        raise SafetyError("list_projects response has no projects array")
    return payload


def list_projects(binary: str, *, include_stats: bool = True) -> list[dict[str, Any]]:
    projects: list[Any] = []
    total: int | None = None
    offset = 0
    precise_offsets = False
    for _ in range(PROJECT_MAX_PAGES):
        page = project_page(binary, offset, include_stats=include_stats)
        rows = page["projects"]
        if not any(key in page for key in ("offset", "limit", "returned", "has_more", "next_offset")):
            if offset or ("total" in page and page["total"] != len(rows)):
                raise SafetyError("list_projects returned an incomplete legacy inventory")
            projects.extend(rows)
            break
        page_total = page.get("total")
        page_limit = page.get("limit")
        if (type(page_total) is not int or page_total < 0
                or type(page.get("offset")) is not int or page["offset"] != offset
                or type(page_limit) is not int or not 1 <= page_limit <= PROJECT_PAGE_SIZE
                or type(page.get("returned")) is not int or page["returned"] != len(rows)
                or len(rows) > page_limit or offset + len(rows) > page_total
                or type(page.get("has_more")) is not bool
                or (total is not None and page_total != total)):
            raise SafetyError("list_projects returned inconsistent pagination")
        total = page_total
        projects.extend(rows)
        if not page["has_more"]:
            if (page.get("next_offset") is not None or offset + page_limit < total
                    or (precise_offsets and offset + len(rows) != total)):
                raise SafetyError("list_projects returned an incomplete inventory")
            if offset + len(rows) < total:
                version = run([binary, "--version"], timeout=10).stdout.strip()
                if version != "codebase-memory-mcp 0.10.8":
                    raise SafetyError("list_projects returned an incomplete inventory")
            break
        # 0.10.8 pages filenames before filtering unreadable/ghost databases.
        # Its empty pages still advance by limit; 0.12.1 supplies next_offset.
        next_offset = page.get("next_offset", offset + page_limit)
        if (type(next_offset) is not int or not offset < next_offset < total
                or (precise_offsets and "next_offset" not in page)
                or ("next_offset" in page and next_offset != offset + len(rows))):
            raise SafetyError("list_projects returned a nonadvancing page")
        precise_offsets = "next_offset" in page
        offset = next_offset
    else:
        raise SafetyError("list_projects exceeded the inventory page limit")
    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for project in projects:
        if not isinstance(project, dict):
            raise SafetyError("list_projects returned a non-object project")
        name = project.get("name")
        root_path = project.get("root_path")
        size_bytes = project.get("size_bytes")
        if (
            not isinstance(name, str)
            or not name
            or "/" in name
            or "\0" in name
            or not isinstance(root_path, str)
            or (include_stats and (type(size_bytes) is not int or size_bytes < 0))
        ):
            raise SafetyError(f"invalid project record: {project!r}")
        if name in names:
            raise SafetyError(f"duplicate project name: {name}")
        names.add(name)
        item = {"name": name, "root_path": root_path}
        if include_stats:
            item.update({
                "size_bytes": size_bytes,
                "nodes": project.get("nodes"),
                "edges": project.get("edges"),
            })
        normalized.append(item)
    return sorted(normalized, key=lambda item: item["name"])


def project_name(binary: str, root: str) -> str:
    physical_root = os.path.realpath(root)
    for project in list_projects(binary, include_stats=False):
        if os.path.realpath(project["root_path"]) == physical_root:
            return project["name"]
    raise SafetyError(f"no indexed project for canonical repository: {root}")


def project_snapshot(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "name": project["name"],
            "root_path": project["root_path"],
            "size_bytes": project["size_bytes"],
        }
        for project in projects
    ]


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()


def manifest_digest(payload: dict[str, Any]) -> str:
    unsigned = dict(payload)
    unsigned.pop("manifest_digest", None)
    return hashlib.sha256(canonical_json(unsigned)).hexdigest()


def manifest_path(raw: str | os.PathLike[str]) -> pathlib.Path:
    path = lexical_absolute_path(raw)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return path
    except OSError as error:
        raise SafetyError(f"cannot inspect manifest path {path}: {error}") from error
    if stat.S_ISLNK(metadata.st_mode):
        raise SafetyError(f"manifest path must not be a symlink: {path}")
    return path



def normalize_prefix(
    raw: str, *, cache_dir: pathlib.Path, home: pathlib.Path
) -> pathlib.Path:
    prefix = pathlib.Path(raw).expanduser()
    if not prefix.is_absolute():
        raise SafetyError(f"ephemeral prefix must be absolute: {raw}")
    prefix = prefix.resolve()
    forbidden = {pathlib.Path("/"), home.resolve(), cache_dir.resolve()}
    if prefix in forbidden:
        raise SafetyError(f"unsafe ephemeral prefix: {prefix}")
    return prefix


def path_is_under(path: pathlib.Path, prefix: pathlib.Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(prefix.resolve(strict=False))
        return True
    except ValueError:
        return False


def declared_root(raw: str) -> pathlib.Path | None:
    path = pathlib.Path(raw).expanduser()
    if not path.is_absolute():
        return None
    return pathlib.Path(os.path.normpath(path))


def dangling_symlink_component(path: pathlib.Path) -> pathlib.Path | None:
    current = pathlib.Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise SafetyError(f"cannot inspect repository path {current}: {error}") from error
        if stat.S_ISLNK(metadata.st_mode):
            try:
                current.resolve(strict=True)
            except (OSError, RuntimeError):
                return current
    return None


def symlink_components(path: pathlib.Path) -> int:
    current = pathlib.Path(path.anchor)
    count = 0
    for part in path.parts[1:]:
        current /= part
        try:
            count += int(current.is_symlink())
        except OSError:
            return sys.maxsize
    return count


def project_for_root(
    projects: list[dict[str, Any]], root: pathlib.Path
) -> dict[str, Any] | None:
    matches = []
    for project in projects:
        raw = project["root_path"]
        if not raw:
            continue
        declared = declared_root(raw)
        if declared is None:
            continue
        try:
            if declared.resolve(strict=False) == root:
                matches.append((project, declared))
        except OSError:
            continue
    exact = [project for project, declared in matches if declared == root]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise SafetyError(f"multiple projects map to canonical root: {root}")
    if not matches:
        return None
    fewest = min(symlink_components(declared) for _, declared in matches)
    preferred = [
        project
        for project, declared in matches
        if symlink_components(declared) == fewest
    ]
    if len(preferred) > 1:
        raise SafetyError(f"multiple projects map to canonical root: {root}")
    return preferred[0]


def build_manifest(
    *,
    projects: list[dict[str, Any]],
    cache_dir: pathlib.Path,
    ephemeral_prefixes: list[pathlib.Path],
    home: pathlib.Path | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    home = lexical_absolute_path(
        pathlib.Path.home() if home is None else home
    )
    platform = sys.platform if platform is None else platform
    inspections: dict[str, dict[str, Any]] = {}
    classifications: dict[str, dict[str, Any]] = {}

    for project in projects:
        raw_root = project["root_path"]
        base = {
            "name": project["name"],
            "root_path": raw_root,
            "size_bytes": project["size_bytes"],
        }
        if not raw_root:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {**base, "reason": "empty_root"},
            }
            continue
        root = declared_root(raw_root)
        if root is None:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "live_root_unmapped",
                    "detail": "repository root is not absolute",
                },
            }
            continue
        dangling = dangling_symlink_component(root)
        if dangling is not None:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "live_root_unmapped",
                    "detail": f"repository path contains dangling symlink: {dangling}",
                },
            }
            continue
        if not root.exists():
            try:
                normalized = root.resolve(strict=False)
            except (OSError, RuntimeError) as error:
                classifications[project["name"]] = {
                    "collection": "protected",
                    "record": {
                        **base,
                        "reason": "live_root_unmapped",
                        "detail": f"cannot resolve missing repository root: {error}",
                    },
                }
                continue
            evidence = reserved_path_evidence(
                [
                    ("lexical_root", root),
                    ("resolved_root", normalized),
                ],
                home=home,
                platform=platform,
            )
            if evidence:
                classifications[project["name"]] = {
                    "collection": "candidates",
                    "record": {
                        **base,
                        "reason": "reserved_missing_root",
                        "lexical_root": str(root),
                        "resolved_root": str(normalized),
                        "reserved_boundaries": evidence,
                    },
                }
                continue
            matching_prefix = next(
                (
                    prefix
                    for prefix in ephemeral_prefixes
                    if path_is_under(normalized, prefix)
                ),
                None,
            )
            if matching_prefix is None:
                classifications[project["name"]] = {
                    "collection": "protected",
                    "record": {
                        **base,
                        "reason": "missing_root_outside_prefix",
                    },
                }
            else:
                classifications[project["name"]] = {
                    "collection": "candidates",
                    "record": {
                        **base,
                        "reason": "ephemeral_missing_root",
                        "ephemeral_prefix": str(matching_prefix),
                    },
                }
            continue
        try:
            details = resolve_repository_details(root)
        except SafetyError as error:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "live_root_unmapped",
                    "detail": str(error),
                },
            }
            continue
        try:
            resolved_root = root.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "live_root_unmapped",
                    "detail": f"cannot resolve repository root: {error}",
                },
            }
            continue
        evidence = repository_reserved_evidence(
            lexical_root=root,
            resolved_root=resolved_root,
            canonical_root=details["canonical_root"],
            common_dir=details["common_dir"],
            home=home,
            platform=platform,
        )
        canonical_reserved = reserved_index_path(
            details["canonical_root"],
            home=home,
            platform=platform,
        )
        common_reserved = reserved_index_path(
            details["common_dir"],
            home=home,
            platform=platform,
        )
        inspections[project["name"]] = {
            "project": project,
            "base": base,
            "root": root,
            "resolved_root": resolved_root,
            "details": details,
            "reserved_boundaries": evidence,
        }
        if canonical_reserved and common_reserved:
            classifications[project["name"]] = {
                "collection": "candidates",
                "record": {
                    **base,
                    "reason": "reserved_live_root",
                    "lexical_root": str(root),
                    "resolved_root": str(resolved_root),
                    "reserved_boundaries": evidence,
                    "canonical_root": str(details["canonical_root"]),
                    "common_dir": str(details["common_dir"]),
                },
            }
            continue
        if canonical_reserved != common_reserved:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "live_root_unmapped",
                    "detail": (
                        "canonical root and Git common dir cross the reserved "
                        "boundary"
                    ),
                },
            }
            continue
        canonical_root = details["canonical_root"]
        try:
            canonical_project = project_for_root(projects, canonical_root)
        except SafetyError as error:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "missing_canonical_graph",
                    "canonical_root": str(canonical_root),
                    "detail": str(error),
                },
            }
            continue
        if canonical_project is None:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **base,
                    "reason": "missing_canonical_graph",
                    "canonical_root": str(canonical_root),
                    "detail": "no registered graph maps to the canonical root",
                },
            }
            continue
        if canonical_project["name"] == project["name"]:
            if evidence:
                classifications[project["name"]] = {
                    "collection": "protected",
                    "record": {
                        **base,
                        "reason": "missing_canonical_graph",
                        "canonical_root": str(canonical_root),
                        "detail": (
                            "reserved alias has no separate final-protected "
                            "canonical graph"
                        ),
                    },
                }
            else:
                classifications[project["name"]] = {
                    "collection": "protected",
                    "record": {**base, "reason": "canonical_root"},
                }
            continue
        classifications[project["name"]] = {
            "collection": "pending_duplicate",
            "record": {
                **base,
                "reason": (
                    "canonical_alias_duplicate"
                    if details["root"] == canonical_root
                    else "linked_worktree_duplicate"
                ),
                "lexical_root": str(root),
                "resolved_root": str(resolved_root),
                "reserved_boundaries": evidence,
                "canonical_root": str(canonical_root),
                "canonical_project": canonical_project["name"],
                "canonical_project_root_path": canonical_project["root_path"],
                "canonical_size_bytes": canonical_project["size_bytes"],
                "common_dir": str(details["common_dir"]),
            },
        }

    for project in projects:
        classification = classifications[project["name"]]
        if classification["collection"] != "pending_duplicate":
            continue
        record = classification["record"]
        inspection = inspections[project["name"]]
        target = classifications.get(record["canonical_project"])
        target_inspection = inspections.get(record["canonical_project"])
        target_is_final_protected = (
            target is not None
            and target["collection"] == "protected"
            and target["record"].get("reason") == "canonical_root"
        )
        if not target_is_final_protected or target_inspection is None:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **inspection["base"],
                    "reason": "missing_canonical_graph",
                    "canonical_root": record["canonical_root"],
                    "detail": (
                        "mapped canonical graph is not a final protected "
                        "project"
                    ),
                },
            }
            continue
        if target_inspection["reserved_boundaries"]:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **inspection["base"],
                    "reason": "missing_canonical_graph",
                    "canonical_root": record["canonical_root"],
                    "detail": "reserved graphs cannot preserve another project",
                },
            }
            continue
        if not inspection["details"]["clone"]["full"]:
            classifications[project["name"]] = {
                "collection": "protected",
                "record": {
                    **inspection["base"],
                    "reason": "canonical_clone_not_full",
                    "canonical_root": record["canonical_root"],
                    "canonical_project": record["canonical_project"],
                },
            }
            continue
        classifications[project["name"]]["collection"] = "candidates"

    candidates = [
        classifications[project["name"]]["record"]
        for project in projects
        if classifications[project["name"]]["collection"] == "candidates"
    ]
    protected = [
        classifications[project["name"]]["record"]
        for project in projects
        if classifications[project["name"]]["collection"] == "protected"
    ]

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "host": socket.gethostname(),
        "cache_dir": str(cache_dir),
        "home": str(home),
        "platform": platform,
        "ephemeral_prefixes": [str(prefix) for prefix in ephemeral_prefixes],
        "operational_preconditions": (
            [RESERVED_ROOT_OPERATIONAL_PRECONDITION]
            if any(
                item["reason"] == "reserved_live_root"
                for item in candidates
            )
            else []
        ),
        "snapshot": project_snapshot(projects),
        "project_bytes": sum(project["size_bytes"] for project in projects),
        "candidates": candidates,
        "protected": protected,
        "blockers": [
            item for item in protected if item["reason"] in HOST_BLOCKING_REASONS
        ],
    }
    payload["manifest_digest"] = manifest_digest(payload)
    validate_manifest_relationships(payload)
    return payload


def write_manifest(path: pathlib.Path, payload: dict[str, Any]) -> None:
    path = manifest_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise SafetyError("manifest publication requires no-follow directory support")
    try:
        parent_descriptor = os.open(
            path.parent,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )
    except OSError as error:
        raise SafetyError(
            f"cannot securely open manifest parent {path.parent}: {error}"
        ) from error
    temporary_name = ""
    temporary_identity: tuple[int, int] | None = None
    try:
        parent_info = os.fstat(parent_descriptor)
        if (
            not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.geteuid()
            or stat.S_IMODE(parent_info.st_mode) & 0o022
        ):
            raise SafetyError(
                f"manifest parent must be owner-controlled and not group/other writable: "
                f"{path.parent}"
            )

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = -1
        for _ in range(128):
            temporary_name = f".{path.name}.{secrets.token_hex(16)}.tmp"
            try:
                descriptor = os.open(
                    temporary_name,
                    flags,
                    0o600,
                    dir_fd=parent_descriptor,
                )
                break
            except FileExistsError:
                continue
        if descriptor < 0:
            raise SafetyError("cannot allocate an exclusive manifest temporary file")

        try:
            temporary_info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(temporary_info.st_mode)
                or temporary_info.st_uid != os.geteuid()
                or temporary_info.st_nlink != 1
                or stat.S_IMODE(temporary_info.st_mode) != 0o600
            ):
                raise SafetyError("manifest temporary file identity is unsafe")
            temporary_identity = (temporary_info.st_dev, temporary_info.st_ino)
            data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
            view = memoryview(data)
            while view:
                written = os.write(descriptor, view)
                view = view[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

        published_info = os.stat(
            temporary_name,
            dir_fd=parent_descriptor,
            follow_symlinks=False,
        )
        if (
            temporary_identity != (published_info.st_dev, published_info.st_ino)
            or not stat.S_ISREG(published_info.st_mode)
            or published_info.st_nlink != 1
        ):
            raise SafetyError("manifest temporary file identity changed before publish")
        os.replace(
            temporary_name,
            path.name,
            src_dir_fd=parent_descriptor,
            dst_dir_fd=parent_descriptor,
        )
        temporary_name = ""
        os.fsync(parent_descriptor)
    finally:
        if temporary_name:
            try:
                current = os.stat(
                    temporary_name,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
                if temporary_identity == (current.st_dev, current.st_ino):
                    os.unlink(temporary_name, dir_fd=parent_descriptor)
            except FileNotFoundError:
                pass
        os.close(parent_descriptor)


def load_manifest(path: pathlib.Path) -> dict[str, Any]:
    path = manifest_path(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            metadata = os.fstat(handle.fileno())
            if not stat.S_ISREG(metadata.st_mode):
                raise SafetyError(f"manifest is not a regular file: {path}")
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise SafetyError(f"cannot read manifest {path}: {error}") from error
    if not isinstance(payload, dict):
        raise SafetyError("manifest must be a JSON object")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise SafetyError("unsupported manifest schema")
    if payload.get("manifest_digest") != manifest_digest(payload):
        raise SafetyError("manifest digest mismatch")
    if payload.get("host") != socket.gethostname():
        raise SafetyError(
            f"manifest host mismatch: {payload.get('host')} != {socket.gethostname()}"
        )
    validate_manifest_relationships(payload)
    return payload


def validate_manifest_relationships(payload: dict[str, Any]) -> None:
    expected_top_level = {
        "schema_version",
        "created_at",
        "host",
        "cache_dir",
        "home",
        "platform",
        "ephemeral_prefixes",
        "operational_preconditions",
        "snapshot",
        "project_bytes",
        "candidates",
        "protected",
        "blockers",
        "manifest_digest",
    }
    if set(payload) != expected_top_level:
        raise SafetyError("manifest top-level fields are invalid")
    if payload["schema_version"] != SCHEMA_VERSION:
        raise SafetyError("unsupported manifest schema")
    if not isinstance(payload["created_at"], str):
        raise SafetyError("manifest created_at must be a string")
    try:
        created_at = dt.datetime.fromisoformat(payload["created_at"])
    except ValueError as error:
        raise SafetyError("manifest created_at is invalid") from error
    if created_at.tzinfo is None:
        raise SafetyError("manifest created_at must include a timezone")
    for key in ("host", "cache_dir", "home", "platform", "manifest_digest"):
        if not isinstance(payload[key], str) or not payload[key]:
            raise SafetyError(f"manifest {key} must be a nonempty string")
    if declared_root(payload["cache_dir"]) is None:
        raise SafetyError("manifest cache_dir must be absolute")
    manifest_home = declared_root(payload["home"])
    if manifest_home is None or str(manifest_home) != payload["home"]:
        raise SafetyError("manifest home must be a normalized absolute path")
    if not isinstance(payload["operational_preconditions"], list) or any(
        not isinstance(value, str)
        for value in payload["operational_preconditions"]
    ):
        raise SafetyError("manifest operational preconditions are invalid")
    if (
        not isinstance(payload["project_bytes"], int)
        or payload["project_bytes"] < 0
    ):
        raise SafetyError("manifest project_bytes must be a nonnegative integer")

    collections: dict[str, list[dict[str, Any]]] = {}
    for key in ("snapshot", "candidates", "protected", "blockers"):
        value = payload.get(key)
        if not isinstance(value, list) or any(
            not isinstance(item, dict) for item in value
        ):
            raise SafetyError(f"manifest {key} must be an array of objects")
        collections[key] = value

    prefixes = payload.get("ephemeral_prefixes")
    if not isinstance(prefixes, list) or any(
        not isinstance(value, str) for value in prefixes
    ):
        raise SafetyError("manifest ephemeral_prefixes must be an array of strings")

    snapshot_fields = {"name", "root_path", "size_bytes"}
    for item in collections["snapshot"]:
        if set(item) != snapshot_fields:
            raise SafetyError("manifest snapshot record fields are invalid")
        if (
            not isinstance(item["root_path"], str)
            or not isinstance(item["size_bytes"], int)
            or item["size_bytes"] < 0
        ):
            raise SafetyError("manifest snapshot record values are invalid")
    if payload["project_bytes"] != sum(
        item["size_bytes"] for item in collections["snapshot"]
    ):
        raise SafetyError("manifest project_bytes disagrees with snapshot")

    names: dict[str, list[str]] = {}
    for key, items in collections.items():
        item_names: list[str] = []
        for item in items:
            name = item.get("name")
            if not isinstance(name, str) or not name:
                raise SafetyError(f"manifest {key} contains an invalid project name")
            item_names.append(name)
        if len(item_names) != len(set(item_names)):
            raise SafetyError(f"manifest {key} contains duplicate project names")
        names[key] = item_names

    snapshot_by_name = {
        item["name"]: item for item in collections["snapshot"]
    }
    candidate_names = set(names["candidates"])
    protected_names = set(names["protected"])
    snapshot_names = set(names["snapshot"])
    if candidate_names & protected_names:
        raise SafetyError("manifest candidates and protected projects overlap")
    if candidate_names | protected_names != snapshot_names:
        raise SafetyError(
            "manifest candidates and protected projects do not partition the snapshot"
        )
    expected_preconditions = (
        [RESERVED_ROOT_OPERATIONAL_PRECONDITION]
        if any(
            item.get("reason") == "reserved_live_root"
            for item in collections["candidates"]
        )
        else []
    )
    if payload["operational_preconditions"] != expected_preconditions:
        raise SafetyError("manifest operational preconditions are invalid")

    base_fields = {"name", "root_path", "size_bytes", "reason"}
    candidate_fields = {
        "ephemeral_missing_root": base_fields | {"ephemeral_prefix"},
        "reserved_missing_root": base_fields
        | {
            "lexical_root",
            "resolved_root",
            "reserved_boundaries",
        },
        "reserved_live_root": base_fields
        | {
            "lexical_root",
            "resolved_root",
            "reserved_boundaries",
            "canonical_root",
            "common_dir",
        },
        "canonical_alias_duplicate": base_fields
        | {
            "lexical_root",
            "resolved_root",
            "reserved_boundaries",
            "canonical_root",
            "canonical_project",
            "canonical_project_root_path",
            "canonical_size_bytes",
            "common_dir",
        },
        "linked_worktree_duplicate": base_fields
        | {
            "lexical_root",
            "resolved_root",
            "reserved_boundaries",
            "canonical_root",
            "canonical_project",
            "canonical_project_root_path",
            "canonical_size_bytes",
            "common_dir",
        },
    }
    protected_fields = {
        "empty_root": base_fields,
        "missing_root_outside_prefix": base_fields,
        "live_root_unmapped": base_fields | {"detail"},
        "missing_canonical_graph": base_fields | {"canonical_root", "detail"},
        "canonical_root": base_fields,
        "canonical_clone_not_full": base_fields
        | {"canonical_root", "canonical_project"},
    }
    for collection, allowed in (
        ("candidates", candidate_fields),
        ("protected", protected_fields),
    ):
        for item in collections[collection]:
            reason = item.get("reason")
            if reason not in allowed:
                raise SafetyError(
                    f"manifest {collection} has unsupported reason: {reason}"
                )
            if set(item) != allowed[reason]:
                raise SafetyError(
                    f"manifest {collection} fields are invalid for {reason}: "
                    f"{item['name']}"
                )
            if reason == "live_root_unmapped":
                if not isinstance(item["detail"], str) or not item["detail"]:
                    raise SafetyError(
                        f"manifest protected detail is invalid: {item['name']}"
                    )
            if reason == "missing_canonical_graph":
                if (
                    not isinstance(item["detail"], str)
                    or not item["detail"]
                    or not isinstance(item["canonical_root"], str)
                    or declared_root(item["canonical_root"]) is None
                ):
                    raise SafetyError(
                        f"manifest missing canonical graph evidence is invalid: "
                        f"{item['name']}"
                    )
            if reason == "canonical_clone_not_full":
                if (
                    not isinstance(item["canonical_project"], str)
                    or not item["canonical_project"]
                    or not isinstance(item["canonical_root"], str)
                    or declared_root(item["canonical_root"]) is None
                ):
                    raise SafetyError(
                        f"manifest clone-health evidence is invalid: "
                        f"{item['name']}"
                    )

    for key in ("candidates", "protected"):
        for item in collections[key]:
            snapshot = snapshot_by_name[item["name"]]
            for field in ("root_path", "size_bytes"):
                if item.get(field) != snapshot.get(field):
                    raise SafetyError(
                        f"manifest {key} record disagrees with snapshot: {item['name']}"
                    )

    protected_by_name = {
        item["name"]: item for item in collections["protected"]
    }
    for item in collections["candidates"]:
        reason = item["reason"]
        if reason == "ephemeral_missing_root":
            if (
                not isinstance(item["ephemeral_prefix"], str)
                or item["ephemeral_prefix"] not in prefixes
            ):
                raise SafetyError(
                    f"manifest candidate has an unknown ephemeral prefix: "
                    f"{item['name']}"
                )
            continue

        string_fields = {"lexical_root", "resolved_root"}
        if reason != "reserved_missing_root":
            string_fields.update({"canonical_root", "common_dir"})
        for field in string_fields:
            value = item[field]
            normalized = declared_root(value) if isinstance(value, str) else None
            if normalized is None or str(normalized) != value:
                raise SafetyError(
                    f"manifest candidate {field} is invalid: {item['name']}"
                )
        registered_root = declared_root(item["root_path"])
        if (
            registered_root is None
            or str(registered_root) != item["lexical_root"]
        ):
            raise SafetyError(
                f"manifest candidate lexical root disagrees with registration: "
                f"{item['name']}"
            )
        evidence = item["reserved_boundaries"]
        if not isinstance(evidence, list):
            raise SafetyError(
                f"manifest candidate reserved boundaries are invalid: "
                f"{item['name']}"
            )
        evidence_paths = [
            ("lexical_root", pathlib.Path(item["lexical_root"])),
            ("resolved_root", pathlib.Path(item["resolved_root"])),
        ]
        if reason != "reserved_missing_root":
            expected_evidence = repository_reserved_evidence(
                lexical_root=pathlib.Path(item["lexical_root"]),
                resolved_root=pathlib.Path(item["resolved_root"]),
                canonical_root=pathlib.Path(item["canonical_root"]),
                common_dir=pathlib.Path(item["common_dir"]),
                home=manifest_home,
                platform=payload["platform"],
            )
        else:
            expected_evidence = reserved_path_evidence(
                evidence_paths,
                home=manifest_home,
                platform=payload["platform"],
            )
        if evidence != expected_evidence:
            raise SafetyError(
                f"manifest reserved boundary evidence is invalid: {item['name']}"
            )
        if reason in {"reserved_missing_root", "reserved_live_root"} and not evidence:
            raise SafetyError(
                f"manifest reserved candidate lacks boundary evidence: "
                f"{item['name']}"
            )
        if reason == "reserved_live_root":
            kinds = {entry["path_kind"] for entry in evidence}
            if not {"canonical_root", "common_dir"} <= kinds:
                raise SafetyError(
                    f"manifest reserved live candidate lacks physical evidence: "
                    f"{item['name']}"
                )
            continue
        if reason == "reserved_missing_root":
            continue

        canonical_name = item["canonical_project"]
        if (
            not isinstance(canonical_name, str)
            or not canonical_name
            or not isinstance(item["canonical_project_root_path"], str)
            or not isinstance(item["canonical_size_bytes"], int)
            or item["canonical_size_bytes"] < 0
        ):
            raise SafetyError(
                f"manifest canonical graph evidence is invalid: {item['name']}"
            )
        canonical = protected_by_name.get(canonical_name)
        if canonical is None or canonical.get("reason") != "canonical_root":
            raise SafetyError(
                "manifest preservation target must be a final protected "
                f"canonical graph: {item['name']}"
            )
        snapshot = snapshot_by_name[canonical_name]
        if (
            item["canonical_project_root_path"] != snapshot["root_path"]
            or item["canonical_size_bytes"] != snapshot["size_bytes"]
        ):
            raise SafetyError(
                f"manifest canonical graph evidence is invalid: {item['name']}"
            )
        canonical_registered = declared_root(snapshot["root_path"])
        if canonical_registered is None:
            raise SafetyError(
                f"manifest canonical graph root is invalid: {item['name']}"
            )
        canonical_target_evidence = repository_reserved_evidence(
            lexical_root=canonical_registered,
            resolved_root=canonical_registered.resolve(strict=False),
            canonical_root=pathlib.Path(item["canonical_root"]),
            common_dir=pathlib.Path(item["common_dir"]),
            home=manifest_home,
            platform=payload["platform"],
        )
        if canonical_target_evidence:
            raise SafetyError(
                f"manifest reserved graph cannot preserve a candidate: "
                f"{item['name']}"
            )

    expected_blockers = [
        item
        for item in collections["protected"]
        if item.get("reason") in HOST_BLOCKING_REASONS
    ]
    actual_blockers = collections["blockers"]
    if sorted(canonical_json(item) for item in actual_blockers) != sorted(
        canonical_json(item) for item in expected_blockers
    ):
        raise SafetyError(
            "manifest blockers must exactly match blocked protected projects"
        )


def validate_snapshot(
    expected: list[dict[str, Any]], projects: list[dict[str, Any]]
) -> None:
    if expected != project_snapshot(projects):
        raise SafetyError("project manifest drift detected")


def db_path(cache_dir: pathlib.Path, project_name: str) -> pathlib.Path:
    if (
        not project_name
        or project_name in {".", ".."}
        or "/" in project_name
        or "\0" in project_name
    ):
        raise SafetyError(f"unsafe project name: {project_name!r}")
    path = cache_dir / f"{project_name}.db"
    if path.parent.resolve() != cache_dir.resolve():
        raise SafetyError(f"project DB escapes cache root: {path}")
    return path


def immutable_connection(path: pathlib.Path) -> sqlite3.Connection:
    encoded_path = urllib.parse.quote(str(path), safe="/")
    return sqlite3.connect(f"file:{encoded_path}?mode=ro&immutable=1", uri=True)


def immutable_project_inventory(cache_dir: pathlib.Path) -> list[dict[str, Any]]:
    # CBM 0.12.1 lists its per-project stores, and even identity-only listing
    # opens them through SQLite's WAL index. Use the same primary-row identity
    # from the main files while the immutable cleanup fingerprints are armed.
    def paths() -> list[pathlib.Path]:
        try:
            return sorted(
                path
                for path in cache_dir.iterdir()
                if path.suffix == ".db" and path.name not in CBM_0121_NONPROJECT_DATABASES
            )
        except OSError as error:
            raise SafetyError(f"cannot enumerate project cache: {cache_dir}: {error}") from error

    inventory = []
    fingerprints = {}
    entries = paths()
    for path in entries:
        baseline = cache_fingerprint(path)
        database = baseline[path.name]
        wal = baseline[f"{path.name}-wal"]
        if database is None or path_exists(pathlib.Path(f"{path}-journal")):
            raise SafetyError(f"project registry database has no stable main file: {path}")
        if wal is not None and wal["size"]:
            raise SafetyError(f"project WAL is nonzero: {path}-wal")
        try:
            with closing(immutable_connection(path)) as connection:
                primary = connection.execute(
                    "SELECT name, root_path FROM projects "
                    "WHERE name <> '' AND instr(name, '::') = 0 LIMIT 2"
                ).fetchall()
        except sqlite3.DatabaseError as error:
            raise SafetyError(f"cannot read immutable project identity: {path}: {error}") from error
        fingerprints[path] = baseline
        # CBM omits stores without a primary row, including shadow-only
        # stores. Keep them in the physical inventory so they cannot drift.
        if not primary:
            continue
        if len(primary) != 1 or primary[0][0] != path.stem or not isinstance(primary[0][1], str):
            raise SafetyError(f"project identity does not match the deletion path: {path}")
        inventory.append(
            {"name": primary[0][0], "root_path": primary[0][1], "size_bytes": database["size"]}
        )
    if entries != paths() or any(
        cache_fingerprint(path) != baseline or path_exists(pathlib.Path(f"{path}-journal"))
        for path, baseline in fingerprints.items()
    ):
        raise SafetyError("project registry changed during immutable inventory")
    return sorted(inventory, key=lambda project: project["name"])


def cache_paths(path: pathlib.Path) -> list[pathlib.Path]:
    return [path, pathlib.Path(f"{path}-wal"), pathlib.Path(f"{path}-shm")]


def path_exists(path: pathlib.Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise SafetyError(f"cannot inspect project cache path {path}: {error}") from error
    return True


def cache_fingerprint(path: pathlib.Path) -> dict[str, dict[str, int] | None]:
    fingerprint: dict[str, dict[str, int] | None] = {}
    for candidate in cache_paths(path):
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            fingerprint[candidate.name] = None
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise SafetyError(
                f"project cache file is non-regular or symlinked: {candidate}"
            )
        fingerprint[candidate.name] = {
            "device": metadata.st_dev,
            "inode": metadata.st_ino,
            "size": metadata.st_size,
            "mtime_ns": metadata.st_mtime_ns,
        }
    return fingerprint


def require_no_unreviewed_sidecars(path: pathlib.Path) -> None:
    suffixes = ("-journal", ".adr.db", ".adr.db-wal", ".adr.db-shm", ".adr.db-journal")
    if any(path_exists(pathlib.Path(f"{path}{suffix}")) for suffix in suffixes):
        raise SafetyError(f"project cache has an ADR sidecar or rollback journal: {path}")


def capture_cache_baseline(
    path: pathlib.Path, expected_size: int
) -> dict[str, dict[str, int] | None]:
    require_no_unreviewed_sidecars(path)
    fingerprint = cache_fingerprint(path)
    database = fingerprint[path.name]
    if database is None:
        raise SafetyError(f"project DB is missing, non-regular, or symlinked: {path}")
    if database["size"] != expected_size:
        raise SafetyError(
            f"project DB size changed for {path.name}: "
            f"{database['size']} != {expected_size}"
        )

    wal_path = pathlib.Path(f"{path}-wal")
    wal = fingerprint[wal_path.name]
    if wal is not None and wal["size"] != 0:
        raise SafetyError(f"project WAL is nonzero: {wal_path}")
    return fingerprint


def require_cache_absent(path: pathlib.Path) -> None:
    residue = [
        str(candidate) for candidate in cache_paths(path) if path_exists(candidate)
    ]
    if residue:
        raise SafetyError("project cache residue remains: " + ", ".join(residue))


def validate_database(
    path: pathlib.Path,
    baseline: dict[str, dict[str, int] | None],
) -> None:
    if cache_fingerprint(path) != baseline:
        raise SafetyError(
            f"project cache fingerprint changed before validation: {path.name}"
        )
    try:
        with closing(immutable_connection(path)) as connection:
            row = connection.execute("PRAGMA quick_check").fetchone()
            adr_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_summaries'"
            ).fetchone()
            if adr_table is not None and connection.execute(
                "SELECT 1 FROM project_summaries LIMIT 1"
            ).fetchone() is not None:
                raise SafetyError(f"project cache contains ADR content: {path}")
    except sqlite3.DatabaseError as error:
        raise SafetyError(f"project DB is corrupt: {path}: {error}") from error
    if not row or row[0] != "ok":
        raise SafetyError(f"project DB quick_check failed: {path}: {row}")
    if cache_fingerprint(path) != baseline:
        raise SafetyError(
            f"project cache fingerprint changed during validation: {path.name}"
        )


def lsof_argv_cost(value: str) -> int:
    return len(os.fsencode(value)) + 1 + struct.calcsize("P")


def lsof_binary() -> str:
    path = pathlib.Path(LSOF_PATH)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise SafetyError(f"lsof is missing or not executable: {path}")
    return str(path)


def lsof_command_prefix(lsof: str) -> list[str]:
    return [lsof, "-nP", "-F0pfn", "-f", "--"]


def holder_inventory(
    *,
    cache_dir: pathlib.Path,
    candidates: list[dict[str, Any]],
    fingerprints: dict[str, dict[str, dict[str, int] | None]],
) -> list[dict[str, str]]:
    inventory: list[dict[str, str]] = []
    kinds = ("db", "wal", "shm")
    for candidate in candidates:
        database = db_path(cache_dir, candidate["name"])
        baseline = fingerprints[candidate["name"]]
        paths = cache_paths(database)
        if len(paths) != len(kinds):
            raise SafetyError(
                f"project cache path invariant failed for {candidate['name']}: "
                f"expected {len(kinds)} paths, got {len(paths)}"
            )
        for kind, path in zip(kinds, paths):
            if baseline[path.name] is not None:
                inventory.append(
                    {
                        "candidate": candidate["name"],
                        "kind": kind,
                        "path": str(path.resolve()),
                    }
                )
    return inventory


def chunk_holder_inventory(
    lsof: str,
    inventory: list[dict[str, str]],
    *,
    budget: int = LSOF_ARGV_BUDGET,
) -> list[list[dict[str, str]]]:
    base = lsof_command_prefix(lsof)
    base_cost = (
        sum(lsof_argv_cost(value) for value in base)
        + struct.calcsize("P")
    )
    chunks: list[list[dict[str, str]]] = []
    current: list[dict[str, str]] = []
    current_cost = base_cost
    for item in inventory:
        item_cost = lsof_argv_cost(item["path"])
        if base_cost + item_cost > budget:
            raise SafetyError(
                f"project cache path exceeds lsof argv budget: {item['path']}"
            )
        if current and current_cost + item_cost > budget:
            chunks.append(current)
            current = []
            current_cost = base_cost
        current.append(item)
        current_cost += item_cost
    if current:
        chunks.append(current)
    return chunks


def parse_lsof_holders(
    output: bytes,
    inventory: list[dict[str, str]],
) -> list[dict[str, str]]:
    by_path = {item["path"]: item for item in inventory}

    current_pid: str | None = None
    current_file = False
    mapped: list[dict[str, str]] = []
    for raw in output.split(b"\0"):
        field = os.fsdecode(raw)
        if field.startswith("\n"):
            field = field[1:]
        if not field or field == "\n":
            continue
        tag, value = field[0], field[1:]
        if tag == "p" and value.isdigit():
            current_pid = value
            current_file = False
        elif tag == "f" and current_pid is not None and value:
            current_file = True
        elif (
            tag == "n"
            and current_pid is not None
            and current_file
            and value in by_path
        ):
            mapped.append({**by_path[value], "pid": current_pid})
            current_file = False
    if mapped:
        return mapped

    current_pid: str | None = None
    current_file = False
    saw_field = False
    for raw in output.split(b"\0"):
        field = os.fsdecode(raw)
        if field.startswith("\n"):
            field = field[1:]
        if not field or field == "\n":
            continue
        saw_field = True
        tag, value = field[0], field[1:]
        if tag == "p":
            if not value.isdigit():
                raise SafetyError("lsof returned malformed process output")
            current_pid = value
            current_file = False
            continue
        if tag == "f":
            if current_pid is None or not value:
                raise SafetyError("lsof returned malformed file output")
            current_file = True
            continue
        if (
            tag != "n"
            or current_pid is None
            or not current_file
            or not value
        ):
            raise SafetyError("lsof returned malformed holder output")
        item = by_path.get(value)
        if item is None:
            raise SafetyError(f"lsof returned an unmapped cache path: {value}")
        current_file = False
    if current_file:
        raise SafetyError("lsof returned an incomplete file record")
    if saw_field:
        raise SafetyError("lsof reported a holder without an attributed cache path")
    return []


def run_holder_chunk(
    lsof: str,
    inventory: list[dict[str, str]],
    *,
    timeout_seconds: int,
) -> None:
    command = [
        *lsof_command_prefix(lsof),
        *(item["path"] for item in inventory),
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as error:
        raise SafetyError("lsof holder sweep timed out") from error
    except OSError as error:
        if error.errno == errno.E2BIG:
            raise SafetyError(
                "lsof holder sweep exceeded the system argv limit"
            ) from error
        raise SafetyError(f"lsof holder sweep failed to start: {error}") from error

    holders = parse_lsof_holders(result.stdout, inventory)
    if holders:
        detail = ", ".join(
            f"candidate={item['candidate']} kind={item['kind']} "
            f"path={item['path']} pid={item['pid']}"
            for item in holders
        )
        raise SafetyError(f"project DB is held: {detail}")
    if result.returncode == 1 and not result.stderr:
        return
    if result.returncode == 0:
        raise SafetyError("lsof returned success without a mapped holder")
    detail = os.fsdecode(result.stderr).strip() or f"exit {result.returncode}"
    raise SafetyError(f"lsof holder sweep failed: {detail}")


def run_holder_sweep(
    lsof: str,
    chunks: list[list[dict[str, str]]],
    *,
    timeout_seconds: int,
) -> None:
    for chunk in chunks:
        run_holder_chunk(
            lsof,
            chunk,
            timeout_seconds=timeout_seconds,
        )


def require_fingerprints(
    *,
    cache_dir: pathlib.Path,
    candidates: list[dict[str, Any]],
    fingerprints: dict[str, dict[str, dict[str, int] | None]],
    phase: str,
) -> None:
    for candidate in candidates:
        path = db_path(cache_dir, candidate["name"])
        require_no_unreviewed_sidecars(path)
        if cache_fingerprint(path) != fingerprints[candidate["name"]]:
            raise SafetyError(
                f"project cache fingerprint changed {phase}: {candidate['name']}"
            )


def revalidate_candidate(
    candidate: dict[str, Any],
    projects: list[dict[str, Any]],
    prefixes: list[pathlib.Path],
    *,
    protected_projects: dict[str, dict[str, Any]] | None = None,
    home: pathlib.Path | None = None,
    platform: str | None = None,
) -> None:
    protected_projects = (
        {} if protected_projects is None else protected_projects
    )
    home = lexical_absolute_path(
        pathlib.Path.home() if home is None else home
    )
    platform = sys.platform if platform is None else platform
    current = next(
        (project for project in projects if project["name"] == candidate["name"]),
        None,
    )
    if current is None:
        raise SafetyError(f"candidate disappeared: {candidate['name']}")
    for field in ("root_path", "size_bytes"):
        if current[field] != candidate[field]:
            raise SafetyError(f"candidate {field} changed: {candidate['name']}")

    root = declared_root(candidate["root_path"])
    if root is None:
        raise SafetyError(f"candidate root is not absolute: {candidate['name']}")
    reason = candidate["reason"]
    if reason == "ephemeral_missing_root":
        dangling = dangling_symlink_component(root)
        if root.exists() or dangling is not None:
            raise SafetyError(f"ephemeral root became live: {root}")
        expected_prefix = pathlib.Path(candidate["ephemeral_prefix"])
        if expected_prefix not in prefixes or not path_is_under(root, expected_prefix):
            raise SafetyError(f"ephemeral prefix guard failed: {root}")
        return

    if reason == "reserved_missing_root":
        dangling = dangling_symlink_component(root)
        if root.exists() or dangling is not None:
            raise SafetyError(f"reserved missing root became live: {root}")
        resolved_root = root.resolve(strict=False)
        evidence = reserved_path_evidence(
            [
                ("lexical_root", root),
                ("resolved_root", resolved_root),
            ],
            home=home,
            platform=platform,
        )
        if (
            str(root) != candidate["lexical_root"]
            or str(resolved_root) != candidate["resolved_root"]
            or evidence != candidate["reserved_boundaries"]
        ):
            raise SafetyError(
                f"reserved missing root relationship changed: {root}"
            )
        return

    if reason not in {
        "reserved_live_root",
        "canonical_alias_duplicate",
        "linked_worktree_duplicate",
    }:
        raise SafetyError(f"unsupported candidate reason: {reason}")

    details = resolve_repository_details(root)
    resolved_root = root.resolve(strict=True)
    evidence = repository_reserved_evidence(
        lexical_root=root,
        resolved_root=resolved_root,
        canonical_root=details["canonical_root"],
        common_dir=details["common_dir"],
        home=home,
        platform=platform,
    )
    if (
        str(root) != candidate["lexical_root"]
        or str(resolved_root) != candidate["resolved_root"]
        or evidence != candidate["reserved_boundaries"]
    ):
        raise SafetyError(f"candidate root changed: {root}")
    if str(details["canonical_root"]) != candidate["canonical_root"]:
        raise SafetyError(f"candidate canonical root changed: {root}")
    if str(details["common_dir"]) != candidate["common_dir"]:
        raise SafetyError(f"candidate Git common dir changed: {root}")
    if reason == "reserved_live_root":
        if not (
            reserved_index_path(
                details["canonical_root"],
                home=home,
                platform=platform,
            )
            and reserved_index_path(
                details["common_dir"],
                home=home,
                platform=platform,
            )
        ):
            raise SafetyError(
                f"reserved live root left its reserved boundary: {root}"
            )
        return

    if reason == "linked_worktree_duplicate":
        if not details["linked_worktree"]:
            raise SafetyError(f"candidate is no longer a linked worktree: {root}")
    else:
        if details["linked_worktree"]:
            raise SafetyError(f"canonical alias became a linked worktree: {root}")
        if declared_root(candidate["root_path"]) == pathlib.Path(
            candidate["canonical_root"]
        ):
            raise SafetyError(f"canonical alias became the canonical path: {root}")
    if not details["clone"]["full"]:
        raise SafetyError(f"candidate canonical clone is not full: {root}")
    protected = protected_projects.get(candidate["canonical_project"])
    if protected is None or protected.get("reason") != "canonical_root":
        raise SafetyError(
            "candidate canonical graph is not final protected: "
            f"{candidate['canonical_project']}"
        )
    canonical = next(
        (
            project
            for project in projects
            if project["name"] == candidate["canonical_project"]
        ),
        None,
    )
    if canonical is None:
        raise SafetyError(f"canonical graph disappeared: {candidate['canonical_project']}")
    if canonical["root_path"] != candidate["canonical_project_root_path"]:
        raise SafetyError(f"canonical graph registration changed: {candidate['canonical_project']}")
    canonical_root = declared_root(canonical["root_path"])
    if canonical_root is None:
        raise SafetyError(
            f"canonical graph root is not absolute: {candidate['canonical_project']}"
        )
    canonical_details = resolve_repository_details(canonical_root)
    if canonical_root.resolve(strict=True) != pathlib.Path(
        candidate["canonical_root"]
    ):
        raise SafetyError(f"canonical graph root changed: {candidate['canonical_project']}")
    if canonical["size_bytes"] != candidate["canonical_size_bytes"]:
        raise SafetyError(f"canonical graph size changed: {candidate['canonical_project']}")
    if (
        str(canonical_details["canonical_root"]) != candidate["canonical_root"]
        or str(canonical_details["common_dir"]) != candidate["common_dir"]
    ):
        raise SafetyError(
            f"canonical graph relationship changed: "
            f"{candidate['canonical_project']}"
        )
    if not canonical_details["clone"]["full"]:
        raise SafetyError(f"candidate canonical clone is not full: {root}")
    canonical_evidence = repository_reserved_evidence(
        lexical_root=canonical_root,
        resolved_root=canonical_root.resolve(strict=True),
        canonical_root=canonical_details["canonical_root"],
        common_dir=canonical_details["common_dir"],
        home=home,
        platform=platform,
    )
    if canonical_evidence:
        raise SafetyError(
            f"reserved canonical graph cannot preserve candidate: {root}"
        )


def delete_project_command(binary: str, project_name: str) -> list[str]:
    payload = json.dumps({"project": project_name}, separators=(",", ":"))
    return [binary, "cli", "delete_project", payload]


def outcome_record(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": candidate["name"],
        "bytes": candidate["size_bytes"],
        "reason": candidate["reason"],
    }


def outcome_report(
    candidates: list[dict[str, Any]],
    *,
    launched: set[str],
    verified_deleted: set[str],
    failed: set[str],
    ambiguous: set[str],
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for key, names in (
        ("launched", launched),
        ("verified_deleted", verified_deleted),
        ("failed", failed),
        ("ambiguous", ambiguous),
    ):
        records = [
            outcome_record(candidate)
            for candidate in candidates
            if candidate["name"] in names
        ]
        report[key] = records
        report[f"{key}_bytes"] = sum(item["bytes"] for item in records)
    return report


def merge_outcome_reports(
    current: dict[str, Any],
    addition: dict[str, Any],
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key in ("launched", "verified_deleted", "failed", "ambiguous"):
        records = [*current[key], *addition[key]]
        merged[key] = records
        merged[f"{key}_bytes"] = sum(item["bytes"] for item in records)
    return merged


def empty_outcome_report() -> dict[str, Any]:
    return outcome_report(
        [],
        launched=set(),
        verified_deleted=set(),
        failed=set(),
        ambiguous=set(),
    )


def deletion_candidate_batches(
    *,
    lsof: str,
    cache_dir: pathlib.Path,
    candidates: list[dict[str, Any]],
    fingerprints: dict[str, dict[str, dict[str, int] | None]],
    budget: int = LSOF_ARGV_BUDGET,
) -> list[list[dict[str, Any]]]:
    base_cost = (
        sum(lsof_argv_cost(value) for value in lsof_command_prefix(lsof))
        + struct.calcsize("P")
    )
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_cost = base_cost
    for candidate in candidates:
        inventory = holder_inventory(
            cache_dir=cache_dir,
            candidates=[candidate],
            fingerprints=fingerprints,
        )
        candidate_cost = sum(
            lsof_argv_cost(item["path"]) for item in inventory
        )
        if base_cost + candidate_cost > budget:
            raise SafetyError(
                f"candidate cache paths exceed lsof argv budget: "
                f"{candidate['name']}"
            )
        if current and (
            len(current) >= DELETE_BATCH_MAX_CANDIDATES
            or current_cost + candidate_cost > budget
        ):
            batches.append(current)
            current = []
            current_cost = base_cost
        current.append(candidate)
        current_cost += candidate_cost
    if current:
        batches.append(current)
    return batches


def terminate_owned_children(
    children: list[dict[str, Any]],
) -> set[str]:
    terminated: set[str] = set()
    for child in children:
        process = child["process"]
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                continue
            terminated.add(child["candidate"]["name"])
    return terminated


def drain_delete_children(
    children: list[dict[str, Any]],
    *,
    deadline: float,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    results: dict[str, dict[str, Any]] = {}
    timed_out: set[str] = set()
    for child in children:
        candidate = child["candidate"]
        process = child["process"]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out.update(
                item["candidate"]["name"]
                for item in children
                if item["candidate"]["name"] not in results
            )
            timed_out.update(terminate_owned_children(children))
            break
        try:
            stdout, stderr = process.communicate(timeout=remaining)
        except subprocess.TimeoutExpired:
            timed_out.update(
                item["candidate"]["name"]
                for item in children
                if item["candidate"]["name"] not in results
            )
            timed_out.update(terminate_owned_children(children))
            break
        results[candidate["name"]] = {
            "returncode": process.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }

    for child in children:
        candidate = child["candidate"]
        process = child["process"]
        if candidate["name"] in results:
            continue
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            timed_out.add(candidate["name"])
            stdout, stderr = process.communicate()
        results[candidate["name"]] = {
            "returncode": process.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
    return results, timed_out


def execute_delete_batch(
    *,
    binary: str,
    lsof: str,
    lsof_timeout_seconds: int,
    cache_dir: pathlib.Path,
    candidates: list[dict[str, Any]],
    fingerprints: dict[str, dict[str, dict[str, int] | None]],
    expected_snapshot: list[dict[str, Any]],
    prefixes: list[pathlib.Path],
    relationship_candidates: list[dict[str, Any]] | None = None,
    protected_projects: dict[str, dict[str, Any]] | None = None,
    home: pathlib.Path | None = None,
    platform: str | None = None,
    read_projects: Callable[[], list[dict[str, Any]]] | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, Any],
]:
    relationship_candidates = (
        candidates
        if relationship_candidates is None
        else relationship_candidates
    )
    protected_projects = (
        {} if protected_projects is None else protected_projects
    )
    deadline = time.monotonic() + DELETE_BATCH_TIMEOUT_SECONDS
    read_inventory = read_projects or partial(list_projects, binary)
    require_fingerprints(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=fingerprints,
        phase="before deletion batch",
    )
    projects = read_inventory()
    validate_snapshot(expected_snapshot, projects)
    for candidate in candidates:
        revalidate_candidate(
            candidate,
            projects,
            prefixes,
            protected_projects=protected_projects,
            home=home,
            platform=platform,
        )
    live_fingerprints = {
        candidate["name"]: cache_fingerprint(
            db_path(cache_dir, candidate["name"])
        )
        for candidate in candidates
    }
    for candidate in candidates:
        live = live_fingerprints[candidate["name"]]
        if live != fingerprints[candidate["name"]]:
            raise SafetyError(
                f"project cache fingerprint changed before deletion batch: "
                f"{candidate['name']}"
            )
        live_fingerprints[candidate["name"]] = live

    inventory = holder_inventory(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=live_fingerprints,
    )
    chunks = chunk_holder_inventory(lsof, inventory)
    if len(chunks) != 1:
        raise SafetyError("deletion batch exceeds one lsof invocation")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SafetyError("deletion batch deadline expired before lsof")
    run_holder_chunk(
        lsof,
        chunks[0],
        timeout_seconds=min(
            lsof_timeout_seconds,
            max(1, math.ceil(remaining)),
        ),
    )
    post_lsof_fingerprints = {
        candidate["name"]: cache_fingerprint(
            db_path(cache_dir, candidate["name"])
        )
        for candidate in candidates
    }
    for candidate in candidates:
        current = post_lsof_fingerprints[candidate["name"]]
        if (
            current != fingerprints[candidate["name"]]
            or current != live_fingerprints[candidate["name"]]
        ):
            raise SafetyError(
                f"project cache fingerprint changed during final holder sweep: "
                f"{candidate['name']}"
            )

    projects = read_inventory()
    validate_snapshot(expected_snapshot, projects)
    registered = {project["name"] for project in projects}
    for candidate in relationship_candidates:
        if candidate["name"] not in registered:
            continue
        revalidate_candidate(
            candidate,
            projects,
            prefixes,
            protected_projects=protected_projects,
            home=home,
            platform=platform,
        )

    require_fingerprints(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=post_lsof_fingerprints,
        phase="during final relationship revalidation",
    )

    children: list[dict[str, Any]] = []
    launched: set[str] = set()
    failed: set[str] = set()
    ambiguous: set[str] = set()
    failure_reasons: list[str] = []
    spawn_failed = False
    for candidate in candidates:
        if deadline - time.monotonic() <= 0:
            failed.add(candidate["name"])
            ambiguous.add(candidate["name"])
            failure_reasons.append(
                f"deletion batch deadline expired before launch: "
                f"{candidate['name']}"
            )
            spawn_failed = True
            break
        try:
            process = subprocess.Popen(
                delete_project_command(binary, candidate["name"]),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as error:
            failed.add(candidate["name"])
            failure_reasons.append(
                f"delete_project spawn failed for {candidate['name']}: {error}"
            )
            spawn_failed = True
            break
        launched.add(candidate["name"])
        children.append({"candidate": candidate, "process": process})

    results, timed_out = drain_delete_children(children, deadline=deadline)
    failed.update(timed_out)
    ambiguous.update(timed_out)
    if timed_out:
        failure_reasons.append(
            "delete_project batch timed out: "
            + ", ".join(
                candidate["name"]
                for candidate in candidates
                if candidate["name"] in timed_out
            )
        )

    try:
        projects = read_inventory()
    except SafetyError as error:
        failed.update(launched)
        ambiguous.update(launched)
        report = outcome_report(
            candidates,
            launched=launched,
            verified_deleted=set(),
            failed=failed,
            ambiguous=ambiguous,
        )
        raise DeleteBatchError(
            f"cannot verify deletion batch: {error}",
            report=report,
            expected_snapshot=expected_snapshot,
            projects=[],
        ) from error

    registered = {project["name"] for project in projects}
    verified_deleted: set[str] = set()
    absent_from_registry: set[str] = set()
    for candidate in candidates:
        name = candidate["name"]
        path = db_path(cache_dir, name)
        try:
            cache_absent = all(
                value is None for value in cache_fingerprint(path).values()
            )
        except SafetyError as error:
            cache_absent = False
            failed.add(name)
            ambiguous.add(name)
            failure_reasons.append(str(error))
        registry_absent = name not in registered
        if registry_absent:
            absent_from_registry.add(name)
        if registry_absent and cache_absent:
            verified_deleted.add(name)
        elif registry_absent and not cache_absent:
            failed.add(name)
            ambiguous.add(name)
            failure_reasons.append(
                f"project cache residue remains: {name}"
            )
        elif not registry_absent and cache_absent:
            failed.add(name)
            ambiguous.add(name)
            failure_reasons.append(
                f"deleted project remains registered: {name}"
            )
        elif name in launched:
            failed.add(name)
            failure_reasons.append(
                f"deleted project remains registered: {name}"
            )
        elif registry_absent or cache_absent:
            failed.add(name)
            ambiguous.add(name)
            failure_reasons.append(
                f"unlaunched candidate state changed: {name}"
            )

        result = results.get(name)
        if result is None:
            if name in launched:
                failed.add(name)
                ambiguous.add(name)
                failure_reasons.append(
                    f"delete_project result is missing for {name}"
                )
            continue
        if result["returncode"] != 0:
            failed.add(name)
            detail = (
                os.fsdecode(result["stderr"]).strip()
                or os.fsdecode(result["stdout"]).strip()
                or f"exit {result['returncode']}"
            )
            failure_reasons.append(
                f"delete_project failed for {name}: {detail}"
            )
        elif name not in verified_deleted:
            failed.add(name)
            failure_reasons.append(
                f"delete_project returned success without full deletion: {name}"
            )

    next_expected_snapshot = [
        item
        for item in expected_snapshot
        if item["name"] not in absent_from_registry
    ]
    try:
        validate_snapshot(next_expected_snapshot, projects)
    except SafetyError as error:
        failed.update(launched)
        ambiguous.update(launched)
        failure_reasons.append(str(error))

    report = outcome_report(
        candidates,
        launched=launched,
        verified_deleted=verified_deleted,
        failed=failed,
        ambiguous=ambiguous,
    )
    if spawn_failed or failed or failure_reasons:
        raise DeleteBatchError(
            "; ".join(failure_reasons) or "deletion batch failed",
            report=report,
            expected_snapshot=next_expected_snapshot,
            projects=projects,
        )
    return next_expected_snapshot, projects, report


def preflight_candidates(
    *,
    binary: str,
    cache_dir: pathlib.Path,
    candidates: list[dict[str, Any]],
    expected_snapshot: list[dict[str, Any]],
    prefixes: list[pathlib.Path],
    lsof_timeout_seconds: int,
    protected_projects: dict[str, dict[str, Any]] | None = None,
    home: pathlib.Path | None = None,
    platform: str | None = None,
    read_projects: Callable[[], list[dict[str, Any]]] | None = None,
    initial_projects: list[dict[str, Any]] | None = None,
) -> tuple[
    dict[str, dict[str, dict[str, int] | None]],
    str | None,
]:
    fingerprints: dict[str, dict[str, dict[str, int] | None]] = {}
    protected_projects = (
        {} if protected_projects is None else protected_projects
    )
    read_inventory = read_projects or partial(list_projects, binary)
    for candidate in candidates:
        projects = initial_projects if initial_projects is not None else read_inventory()
        validate_snapshot(expected_snapshot, projects)
        revalidate_candidate(
            candidate,
            projects,
            prefixes,
            protected_projects=protected_projects,
            home=home,
            platform=platform,
        )
        path = db_path(cache_dir, candidate["name"])
        fingerprints[candidate["name"]] = capture_cache_baseline(
            path, candidate["size_bytes"]
        )
    if not candidates:
        return fingerprints, None

    lsof = lsof_binary()
    inventory = holder_inventory(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=fingerprints,
    )
    chunks = chunk_holder_inventory(lsof, inventory)

    run_holder_sweep(
        lsof,
        chunks,
        timeout_seconds=lsof_timeout_seconds,
    )
    require_fingerprints(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=fingerprints,
        phase="during the before-holder sweep",
    )
    if initial_projects is not None:
        validate_snapshot(expected_snapshot, read_inventory())
    for candidate in candidates:
        path = db_path(cache_dir, candidate["name"])
        validate_database(path, fingerprints[candidate["name"]])
    require_fingerprints(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=fingerprints,
        phase="after database validation",
    )
    run_holder_sweep(
        lsof,
        chunks,
        timeout_seconds=lsof_timeout_seconds,
    )
    require_fingerprints(
        cache_dir=cache_dir,
        candidates=candidates,
        fingerprints=fingerprints,
        phase="during the after-holder sweep",
    )
    return fingerprints, lsof


def runtime_protected_candidates(
    payload: dict[str, Any], names: list[str]
) -> list[dict[str, Any]]:
    if len(names) != len(set(names)):
        raise SafetyError("duplicate --protect-candidate name")

    snapshot_names = {item["name"] for item in payload["snapshot"]}
    candidates = {item["name"] for item in payload["candidates"]}
    for name in names:
        if name not in snapshot_names:
            raise SafetyError(f"unknown --protect-candidate name: {name}")
        if name not in candidates:
            raise SafetyError(f"project is not a manifest candidate: {name}")
    selected_names = set(names)
    return [
        item
        for item in payload["candidates"]
        if item["name"] in selected_names
    ]


def candidate_execution_summary(
    *,
    manifest_candidates: list[dict[str, Any]],
    eligible_candidates: list[dict[str, Any]],
    runtime_protected: list[dict[str, Any]],
    fingerprints: dict[str, dict[str, dict[str, int] | None]],
) -> dict[str, Any]:
    manifest_bytes = sum(item["size_bytes"] for item in manifest_candidates)
    eligible_bytes = sum(item["size_bytes"] for item in eligible_candidates)
    protected_report = [
        {
            "name": item["name"],
            "reason": item["reason"],
            "bytes": item["size_bytes"],
        }
        for item in runtime_protected
    ]
    return {
        "candidates": len(manifest_candidates),
        "candidate_bytes": manifest_bytes,
        "manifest_candidates": len(manifest_candidates),
        "manifest_candidate_bytes": manifest_bytes,
        "eligible_candidates": len(eligible_candidates),
        "eligible_candidate_bytes": eligible_bytes,
        "preflighted": len(fingerprints),
        "preflighted_bytes": sum(
            candidate["size_bytes"]
            for candidate in eligible_candidates
            if candidate["name"] in fingerprints
        ),
        "runtime_protected": protected_report,
        "runtime_protected_bytes": sum(
            item["bytes"] for item in protected_report
        ),
    }


def audit(args: argparse.Namespace) -> int:
    output_path = manifest_path(args.manifest)
    binary = cbm_binary(args.cbm_bin)
    cache_dir = cbm_cache_dir(args.cache_dir)
    home = lexical_absolute_path(pathlib.Path.home())
    prefixes = sorted(
        {
            normalize_prefix(value, cache_dir=cache_dir, home=home)
            for value in args.ephemeral_prefix
        }
    )
    projects = list_projects(binary)
    payload = build_manifest(
        projects=projects,
        cache_dir=cache_dir,
        ephemeral_prefixes=prefixes,
        home=home,
        platform=sys.platform,
    )
    write_manifest(output_path, payload)
    print(
        json.dumps(
            {
                "action": "audit",
                "manifest": str(output_path),
                "projects": len(projects),
                "project_bytes": payload["project_bytes"],
                "candidates": len(payload["candidates"]),
                "protected": len(payload["protected"]),
                "blockers": len(payload["blockers"]),
                "candidate_bytes": sum(
                    item["size_bytes"] for item in payload["candidates"]
                ),
                "operational_preconditions": payload[
                    "operational_preconditions"
                ],
                "applied": False,
            },
            sort_keys=True,
        )
    )
    return 0


def prune(args: argparse.Namespace) -> int:
    input_path = manifest_path(args.manifest)
    payload = load_manifest(input_path)
    runtime_protected = runtime_protected_candidates(
        payload, args.protect_candidate
    )
    protected_names = {item["name"] for item in runtime_protected}
    eligible_candidates = [
        item
        for item in payload["candidates"]
        if item["name"] not in protected_names
    ]
    binary = cbm_binary(args.cbm_bin)
    cache_dir = cbm_cache_dir(args.cache_dir)
    if str(cache_dir) != payload.get("cache_dir"):
        raise SafetyError(
            f"cache root mismatch: {cache_dir} != {payload.get('cache_dir')}"
        )
    home = lexical_absolute_path(pathlib.Path.home())
    if payload["home"] != str(home):
        raise SafetyError(
            f"manifest home mismatch: {payload['home']} != {home}"
        )
    if payload["platform"] != sys.platform:
        raise SafetyError(
            f"manifest platform mismatch: {payload['platform']} != {sys.platform}"
        )
    prefixes = []
    for value in payload["ephemeral_prefixes"]:
        normalized = normalize_prefix(value, cache_dir=cache_dir, home=home)
        if value != str(normalized):
            raise SafetyError(
                f"manifest ephemeral prefix is not normalized: {value}"
            )
        prefixes.append(normalized)
    read_projects = partial(list_projects, binary)
    initial_projects = None
    version = run([binary, "--version"], timeout=10).stdout.strip()
    if version == "codebase-memory-mcp 0.12.1":
        read_projects = partial(immutable_project_inventory, cache_dir)
        if eligible_candidates:
            # The native delete must resolve to the same cache scanned here.
            native_cache = pathlib.Path(
                os.environ.get("CBM_CACHE_DIR")
                or home / ".cache" / "codebase-memory-mcp"
            ).resolve()
            if cache_dir != native_cache:
                raise SafetyError("set CBM_CACHE_DIR to the reviewed project cache")
            # Use the reviewed rows provisionally to select and sweep exact
            # paths. Verify the whole registry before opening candidates for
            # integrity checks, rather than bypassing the holder order.
            initial_projects = payload["snapshot"]
    elif eligible_candidates and version not in {
        "codebase-memory-mcp 0.10.8", "codebase-memory-mcp 0.13.0"
    }:
        raise SafetyError(f"unsupported codebase-memory-mcp cache-prune version: {version!r}")
    projects = initial_projects if initial_projects is not None else read_projects()
    validate_snapshot(payload["snapshot"], projects)
    if payload["blockers"] and not args.allow_blocked_manifest:
        reasons = sorted({item["reason"] for item in payload["blockers"]})
        raise SafetyError(
            "host cache manifest is blocked: " + ", ".join(reasons)
        )

    expected_snapshot = list(payload["snapshot"])
    protected_projects = {
        item["name"]: item for item in payload["protected"]
    }
    for candidate in runtime_protected:
        revalidate_candidate(
            candidate,
            projects,
            prefixes,
            protected_projects=protected_projects,
            home=home,
            platform=sys.platform,
        )
    fingerprints, lsof = preflight_candidates(
        binary=binary,
        cache_dir=cache_dir,
        candidates=eligible_candidates,
        expected_snapshot=expected_snapshot,
        prefixes=prefixes,
        lsof_timeout_seconds=args.lsof_timeout_seconds,
        protected_projects=protected_projects,
        home=home,
        platform=sys.platform,
        read_projects=read_projects,
        initial_projects=initial_projects,
    )
    execution_summary = candidate_execution_summary(
        manifest_candidates=payload["candidates"],
        eligible_candidates=eligible_candidates,
        runtime_protected=runtime_protected,
        fingerprints=fingerprints,
    )

    if not args.apply:
        print(
            json.dumps(
                {
                    "action": "prune",
                    "manifest": str(input_path),
                    **execution_summary,
                    "projects": len(projects),
                    "project_bytes": sum(
                        project["size_bytes"] for project in projects
                    ),
                    "blocked_manifest_allowed": args.allow_blocked_manifest,
                    "lsof_timeout_seconds": args.lsof_timeout_seconds,
                    "operational_preconditions": payload[
                        "operational_preconditions"
                    ],
                    "applied": False,
                },
                sort_keys=True,
            )
        )
        return 0

    before_projects = len(projects)
    before_bytes = sum(project["size_bytes"] for project in projects)
    outcomes = empty_outcome_report()
    try:
        if eligible_candidates and lsof is None:
            raise SafetyError("lsof is required for cache pruning")
        batches = deletion_candidate_batches(
            lsof=lsof or LSOF_PATH,
            cache_dir=cache_dir,
            candidates=eligible_candidates,
            fingerprints=fingerprints,
        )
        for batch in batches:
            try:
                expected_snapshot, projects, report = execute_delete_batch(
                    binary=binary,
                    lsof=lsof or LSOF_PATH,
                    lsof_timeout_seconds=args.lsof_timeout_seconds,
                    cache_dir=cache_dir,
                    candidates=batch,
                    fingerprints=fingerprints,
                    expected_snapshot=expected_snapshot,
                    prefixes=prefixes,
                    relationship_candidates=payload["candidates"],
                    protected_projects=protected_projects,
                    home=home,
                    platform=sys.platform,
                    read_projects=read_projects,
                )
            except DeleteBatchError as error:
                outcomes = merge_outcome_reports(outcomes, error.report)
                expected_snapshot = error.expected_snapshot
                projects = error.projects
                raise
            outcomes = merge_outcome_reports(outcomes, report)
    except SafetyError as error:
        already_deleted = [
            item["name"] for item in outcomes["verified_deleted"]
        ]
        raise SafetyError(
            f"{error}; delete_outcomes="
            f"{json.dumps(outcomes, sort_keys=True, separators=(',', ':'))}; "
            f"already_deleted={json.dumps(already_deleted)}"
        ) from error

    deleted = outcomes["verified_deleted"]
    print(
        json.dumps(
            {
                "action": "prune",
                "manifest": str(input_path),
                **execution_summary,
                "applied": True,
                "deleted": deleted,
                "deleted_bytes": outcomes["verified_deleted_bytes"],
                "launched": outcomes["launched"],
                "launched_bytes": outcomes["launched_bytes"],
                "verified_deleted": outcomes["verified_deleted"],
                "verified_deleted_bytes": outcomes["verified_deleted_bytes"],
                "failed": outcomes["failed"],
                "failed_bytes": outcomes["failed_bytes"],
                "ambiguous": outcomes["ambiguous"],
                "ambiguous_bytes": outcomes["ambiguous_bytes"],
                "skipped": [],
                "blocked_manifest_allowed": args.allow_blocked_manifest,
                "lsof_timeout_seconds": args.lsof_timeout_seconds,
                "operational_preconditions": payload[
                    "operational_preconditions"
                ],
                "before_projects": before_projects,
                "before_bytes": before_bytes,
                "after_projects": len(projects),
                "after_bytes": sum(
                    project["size_bytes"] for project in projects
                ),
            },
            sort_keys=True,
        )
    )
    return 0


def lsof_timeout_seconds(value: str) -> int:
    try:
        timeout = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "--lsof-timeout-seconds must be an integer"
        ) from error
    if not LSOF_TIMEOUT_MIN_SECONDS <= timeout <= LSOF_TIMEOUT_MAX_SECONDS:
        raise argparse.ArgumentTypeError(
            "--lsof-timeout-seconds must be between "
            f"{LSOF_TIMEOUT_MIN_SECONDS} and {LSOF_TIMEOUT_MAX_SECONDS}"
        )
    return timeout


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser()
    subparsers = root.add_subparsers(dest="command", required=True)

    resolve = subparsers.add_parser("resolve")
    resolve.add_argument("repo")

    resolve_index = subparsers.add_parser("resolve-index")
    resolve_index.add_argument("repo")

    name = subparsers.add_parser("project-name")
    name.add_argument("repo")
    name.add_argument("--cbm-bin")

    audit_parser = subparsers.add_parser("audit")
    audit_parser.add_argument("--manifest", required=True)
    audit_parser.add_argument("--ephemeral-prefix", action="append", default=[])
    audit_parser.add_argument("--cache-dir")
    audit_parser.add_argument("--cbm-bin")

    prune_parser = subparsers.add_parser("prune")
    prune_parser.add_argument("--manifest", required=True)
    prune_parser.add_argument("--cache-dir")
    prune_parser.add_argument("--cbm-bin")
    prune_parser.add_argument("--apply", action="store_true")
    prune_parser.add_argument("--allow-blocked-manifest", action="store_true")
    prune_parser.add_argument("--protect-candidate", action="append", default=[])
    prune_parser.add_argument(
        "--lsof-timeout-seconds",
        type=lsof_timeout_seconds,
        default=LSOF_TIMEOUT_SECONDS,
    )
    return root


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == "resolve":
            print(json.dumps(resolve_repository(args.repo), sort_keys=True))
            return 0
        if args.command == "resolve-index":
            print(json.dumps(resolve_index_repository(args.repo), sort_keys=True))
            return 0
        if args.command == "project-name":
            print(project_name(cbm_binary(args.cbm_bin), args.repo))
            return 0
        if args.command == "audit":
            return audit(args)
        if args.command == "prune":
            return prune(args)
    except SafetyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2 if args.command == "resolve-index" else 1
    raise AssertionError(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
