from __future__ import annotations

import errno
import hashlib
import importlib.util
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE_PATH = (
    ROOT
    / "skills"
    / "codebase-memory-mcp"
    / "scripts"
    / "codebase_memory_cache.py"
)
SCRIPT = (
    ROOT
    / "skills"
    / "codebase-memory-mcp"
    / "scripts"
    / "codebase-memory-graph.sh"
)

SPEC = importlib.util.spec_from_file_location("codebase_memory_cache", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load {MODULE_PATH}")
CBM = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CBM)


def command(*args: str, cwd: pathlib.Path | None = None) -> str:
    return subprocess.run(
        args,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def init_repo(path: pathlib.Path) -> None:
    path.mkdir()
    command("git", "init", "-q", "-b", "main", str(path))
    command("git", "-C", str(path), "config", "user.name", "Test User")
    command("git", "-C", str(path), "config", "user.email", "test@example.test")
    (path / "README.md").write_text("fixture\n")
    command("git", "-C", str(path), "add", "README.md")
    command("git", "-C", str(path), "commit", "-qm", "test: fixture")


def sqlite_file(path: pathlib.Path) -> int:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE proof (value TEXT)")
    connection.commit()
    connection.close()
    return path.stat().st_size


def wal_project(path: pathlib.Path, name: str, root: str, *, adr: bool = False) -> int:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE projects (name TEXT PRIMARY KEY, root_path TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO projects VALUES (?, ?)", ((name, root), (f"{name}::missed", root))
        )
        if adr:
            connection.execute("CREATE TABLE project_summaries (summary TEXT)")
            connection.execute("INSERT INTO project_summaries VALUES ('keep this decision')")
        connection.commit()
    finally:
        connection.close()
    pathlib.Path(f"{path}-wal").write_bytes(b"")
    pathlib.Path(f"{path}-shm").write_bytes(bytes(32768))
    return path.stat().st_size


class ProjectInventoryTests(unittest.TestCase):
    @staticmethod
    def project(name: str) -> dict:
        return {"name": name, "root_path": f"/repos/{name}", "size_bytes": 1,
                "nodes": 2, "edges": 3}

    @staticmethod
    def response(payload: dict, *, envelope: bool = False):
        if envelope:
            payload = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        return subprocess.CompletedProcess([], 0, json.dumps(payload), "")

    def test_legacy_direct_response_requests_detailed_json(self) -> None:
        project = self.project("one")
        with mock.patch.object(CBM, "run", return_value=self.response({"projects": [project]})) as run:
            self.assertEqual(CBM.list_projects("backend"), [project])
        args = run.call_args.args[0]
        self.assertEqual(args[:3], ["backend", "cli", "list_projects"])
        self.assertEqual(args[-1], "--json")
        self.assertEqual(json.loads(args[3]), {
            "format": "json", "detail": "stats", "include_details": True,
            "limit": 100, "offset": 0,
        })

    def test_modern_envelope_paginates_before_repository_lookup(self) -> None:
        first = {"projects": [{"name": name, "root_path": f"/repos/{name}"}
                               for name in ("two", "one")],
                 "total": 3, "offset": 0, "limit": 2, "returned": 2,
                 "has_more": True, "next_offset": 2}
        second = {"projects": [{"name": "three", "root_path": "/repos/three"}], "total": 3,
                  "offset": 2, "limit": 2, "returned": 1, "has_more": False}
        with mock.patch.object(CBM, "run", side_effect=[
            self.response(first, envelope=True), self.response(second, envelope=True),
        ]) as run:
            self.assertEqual(CBM.project_name("backend", "/repos/three"), "three")
        self.assertEqual([json.loads(call.args[0][3])["offset"]
                          for call in run.call_args_list], [0, 2])
        for call in run.call_args_list:
            arguments = json.loads(call.args[0][3])
            self.assertFalse(arguments["include_details"])
            self.assertEqual(arguments["detail"], "identity")

    def test_legacy_ghost_page_advances_by_limit(self) -> None:
        first = {"projects": [], "total": 3, "offset": 0, "limit": 2,
                 "returned": 0, "has_more": True}
        second = {"projects": [self.project("one")], "total": 3,
                  "offset": 2, "limit": 2, "returned": 1, "has_more": False}
        with mock.patch.object(CBM, "run", side_effect=[
            self.response(first), self.response(second),
        ]) as run:
            self.assertEqual(CBM.list_projects("backend"), [self.project("one")])
        self.assertEqual(json.loads(run.call_args_list[1].args[0][3])["offset"], 2)

    def test_invalid_or_incomplete_inventory_fails_closed(self) -> None:
        project = self.project("one")
        payloads = [
            [],
            {"content": [{"type": "text", "text": "projects: one"}]},
            {"isError": True, "content": [{"type": "text", "text": "{}"}]},
            {"content": [{"type": "text", "text": "{}"}, {"type": "text", "text": "{}"}]},
            {"projects": [project], "total": 2},
            {"projects": [project], "total": 2, "offset": 0, "limit": 1,
             "returned": 1, "has_more": False},
            {"projects": [project], "total": 2, "offset": 0, "limit": 1,
             "returned": 1, "has_more": True, "next_offset": 0},
            {"projects": [project], "total": 1, "offset": 0, "limit": 1,
             "returned": 0, "has_more": False},
            {"projects": [{**project, "size_bytes": True}]},
            {"projects": [{"name": "one", "root_path": "/repos/one"}]},
        ]
        for payload in payloads:
            with self.subTest(payload=payload), mock.patch.object(
                CBM, "run", return_value=self.response(payload),
            ), self.assertRaises(CBM.SafetyError):
                CBM.list_projects("backend")

    def test_terminal_gap_requires_the_exact_legacy_backend(self) -> None:
        page = {"projects": [self.project("one")], "total": 2,
                "offset": 0, "limit": 100, "returned": 1, "has_more": False}
        for version in ("codebase-memory-mcp 0.10.8", "codebase-memory-mcp 0.12.1", "unknown"):
            with self.subTest(version=version), mock.patch.object(CBM, "run", side_effect=[
                self.response(page), subprocess.CompletedProcess([], 0, version + "\n", ""),
            ]) as run:
                if version.endswith("0.10.8"):
                    self.assertEqual(CBM.list_projects("backend"), [self.project("one")])
                else:
                    with self.assertRaises(CBM.SafetyError):
                        CBM.list_projects("backend")
                self.assertEqual(run.call_args.args[0], ["backend", "--version"])

    def test_duplicate_names_and_total_drift_fail_closed(self) -> None:
        first = {"projects": [self.project("one")], "total": 2,
                 "offset": 0, "limit": 1, "returned": 1,
                 "has_more": True, "next_offset": 1}
        second = {**first, "offset": 1, "has_more": False}
        second.pop("next_offset")
        for final in (second, {**second, "total": 3},
                      {**second, "projects": [], "returned": 0}):
            with self.subTest(final=final), mock.patch.object(CBM, "run", side_effect=[
                self.response(first), self.response(final),
            ]), self.assertRaises(CBM.SafetyError):
                CBM.list_projects("backend")

    def test_inventory_page_budget_is_bounded(self) -> None:
        def page(binary, offset, *, include_stats):
            return {"projects": [], "total": 10, "offset": offset,
                    "limit": 1, "returned": 0, "has_more": True}
        with mock.patch.object(CBM, "PROJECT_MAX_PAGES", 2), mock.patch.object(
            CBM, "project_page", side_effect=page,
        ), self.assertRaisesRegex(CBM.SafetyError, "page limit"):
            CBM.list_projects("backend")


class ResolverTests(unittest.TestCase):
    def test_synthetic_root_is_reserved(self) -> None:
        home = pathlib.Path("/Users/fixture")
        for platform in ("darwin", "linux"):
            self.assertTrue(CBM.synthetic_index_path(
                home / "GIT/_Synthetic/github.com/example/repo/task",
                home=home, platform=platform,
            ))
            self.assertFalse(CBM.synthetic_index_path(
                home / "GIT/_Synthetic-extra/repo", home=home, platform=platform,
            ))
            self.assertFalse(CBM.reserved_index_path(
                home / "GIT/_Synthetic/repo", home=home, platform=platform,
            ))  # New indexing denial must not authorize cache cleanup.

    def test_moved_synthetic_repository_remains_denied(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            (repo / ".git/gwt-synthetic.json").write_text('{"kind":"snapshot"}\n')
            with mock.patch.object(CBM, "reserved_index_path", return_value=False):
                with self.assertRaisesRegex(CBM.SafetyError, "synthetic history"):
                    CBM.resolve_index_repository(repo)

    def test_synthetic_alias_and_linked_worktree_remain_denied(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            repo = home / "GIT/_Synthetic/github.com/example/repo/task"
            repo.parent.mkdir(parents=True)
            init_repo(repo)
            alias = temp / "ordinary-alias"
            alias.symlink_to(repo, target_is_directory=True)
            linked = temp / "linked"
            command("git", "-C", str(repo), "worktree", "add", "-q", "-b", "linked", str(linked))
            with mock.patch.object(CBM, "reserved_index_path", return_value=False):
                for candidate in (alias, linked):
                    with self.assertRaisesRegex(CBM.SafetyError, "synthetic"):
                        CBM.resolve_index_repository(candidate, home=home)

    def test_main_and_linked_worktree_resolve_to_same_owner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            main = temp / "main"
            worktree = temp / "branch"
            init_repo(main)
            command(
                "git",
                "-C",
                str(main),
                "worktree",
                "add",
                "-q",
                "-b",
                "feature",
                str(worktree),
            )
            main_result = CBM.resolve_repository(main)
            worktree_result = CBM.resolve_repository(worktree)
            self.assertEqual(main_result["canonical_root"], str(main.resolve()))
            self.assertEqual(worktree_result["canonical_root"], str(main.resolve()))
            self.assertFalse(main_result["linked_worktree"])
            self.assertTrue(worktree_result["linked_worktree"])

    def test_separate_clones_remain_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            first = temp / "first"
            second = temp / "second"
            init_repo(first)
            command("git", "clone", "-q", str(first), str(second))
            self.assertNotEqual(
                CBM.resolve_repository(first)["canonical_root"],
                CBM.resolve_repository(second)["canonical_root"],
            )

    def test_symlink_is_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            repo = temp / "repo"
            alias = temp / "alias"
            init_repo(repo)
            alias.symlink_to(repo, target_is_directory=True)
            self.assertEqual(
                CBM.resolve_repository(alias)["canonical_root"], str(repo.resolve())
            )

    def test_missing_bare_and_invalid_paths_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            bare = temp / "bare.git"
            invalid = temp / "invalid"
            invalid.mkdir()
            command("git", "init", "-q", "--bare", str(bare))
            for path in (temp / "missing", bare, invalid):
                with self.subTest(path=path):
                    with self.assertRaises(CBM.SafetyError):
                        CBM.resolve_repository(path)

    def test_resolve_index_rewrites_reserved_linked_worktree_and_subdir(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            home.mkdir()
            owner = temp / "owner"
            linked = home / ".codex" / "worktrees" / "feature"
            linked.parent.mkdir(parents=True)
            init_repo(owner)
            command(
                "git",
                "-C",
                str(owner),
                "worktree",
                "add",
                "-q",
                "-b",
                "feature",
                str(linked),
            )
            subdir = linked / "nested"
            subdir.mkdir()

            for requested in (linked, subdir):
                with self.subTest(requested=requested):
                    result = CBM.resolve_index_repository(
                        requested,
                        home=home,
                        platform="darwin",
                    )
                    self.assertEqual(
                        result["canonical_root"],
                        str(owner.resolve()),
                    )
                    self.assertTrue(result["linked_worktree"])

    def test_resolve_index_rejects_reserved_independent_roots(self) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            home.mkdir()
            cases = (
                home / ".codex" / "worktrees" / "repo",
                home / "GIT" / "_Worktrees" / "repo",
                temp / "project-lower" / ".worktrees" / "repo",
                temp / "project-mixed" / ".WorkTrees" / "repo",
            )
            for repo in cases:
                repo.parent.mkdir(parents=True, exist_ok=True)
                init_repo(repo)
                with self.subTest(repo=repo):
                    with self.assertRaisesRegex(
                        CBM.SafetyError,
                        "reserved for indexing",
                    ):
                        CBM.resolve_index_repository(
                            repo,
                            home=home,
                            platform="darwin",
                        )

            for reserved in (
                pathlib.Path("/tmp/repo"),
                pathlib.Path("/private/tmp/repo"),
            ):
                with self.subTest(reserved=reserved):
                    self.assertTrue(
                        CBM.reserved_index_path(
                            reserved,
                            home=home,
                            platform="darwin",
                        )
                    )

            with tempfile.TemporaryDirectory(
                prefix="cbm-index-",
                dir="/tmp",
            ) as tmp_directory:
                tmp_repo = pathlib.Path(tmp_directory) / "repo"
                init_repo(tmp_repo)
                with self.assertRaisesRegex(
                    CBM.SafetyError,
                    "reserved for indexing",
                ):
                    CBM.resolve_index_repository(
                        tmp_repo,
                        home=home,
                        platform="darwin",
                    )

    def test_worktrees_component_is_case_insensitive_only_on_darwin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            candidate = temp / ".WorkTrees" / "repo"
            self.assertTrue(
                CBM.reserved_index_path(
                    candidate,
                    home=home,
                    platform="darwin",
                )
            )
            self.assertFalse(
                CBM.reserved_index_path(
                    candidate,
                    home=home,
                    platform="linux",
                )
            )

    def test_resolve_index_rejects_reserved_owner_and_symlink_bypasses(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            home.mkdir()

            reserved_owner = home / ".codex" / "worktrees" / "owner"
            reserved_owner.parent.mkdir(parents=True)
            init_repo(reserved_owner)
            linked = temp / "linked"
            command(
                "git",
                "-C",
                str(reserved_owner),
                "worktree",
                "add",
                "-q",
                "-b",
                "linked",
                str(linked),
            )
            with self.assertRaisesRegex(
                CBM.SafetyError,
                "owning checkout.*reserved",
            ):
                CBM.resolve_index_repository(
                    linked,
                    home=home,
                    platform="darwin",
                )

            safe_repo = temp / "safe-repo"
            init_repo(safe_repo)
            reserved_alias = home / "GIT" / "_Worktrees" / "alias"
            reserved_alias.parent.mkdir(parents=True)
            reserved_alias.symlink_to(safe_repo, target_is_directory=True)
            with self.assertRaisesRegex(
                CBM.SafetyError,
                "requested lexical path.*reserved",
            ):
                CBM.resolve_index_repository(
                    reserved_alias,
                    home=home,
                    platform="darwin",
                )

            independent_reserved = home / ".codex" / "worktrees" / "clone"
            init_repo(independent_reserved)
            safe_alias = temp / "safe-alias"
            safe_alias.symlink_to(
                independent_reserved,
                target_is_directory=True,
            )
            with self.assertRaisesRegex(
                CBM.SafetyError,
                "reserved for indexing",
            ):
                CBM.resolve_index_repository(
                    safe_alias,
                    home=home,
                    platform="darwin",
                )

    def test_resolve_index_keeps_separate_safe_clones_distinct(self) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            first = temp / "first"
            second = temp / "second"
            init_repo(first)
            command("git", "clone", "-q", str(first), str(second))
            first_result = CBM.resolve_index_repository(first, home=home)
            second_result = CBM.resolve_index_repository(second, home=home)
            self.assertEqual(first_result["canonical_root"], str(first.resolve()))
            self.assertEqual(
                second_result["canonical_root"],
                str(second.resolve()),
            )

    def test_resolve_index_missing_bare_invalid_ambiguous_and_nul_fail(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()) as directory:
            temp = pathlib.Path(directory)
            home = temp / "home"
            bare = temp / "bare.git"
            invalid = temp / "invalid"
            invalid.mkdir()
            command("git", "init", "-q", "--bare", str(bare))
            for path in (temp / "missing", bare, invalid, "bad\0path"):
                with self.subTest(path=path):
                    with self.assertRaises(CBM.SafetyError):
                        CBM.resolve_index_repository(path, home=home)

            owner = temp / "owner"
            linked = temp / "linked"
            alias = temp / "owner-alias"
            init_repo(owner)
            command(
                "git",
                "-C",
                str(owner),
                "worktree",
                "add",
                "-q",
                "-b",
                "linked",
                str(linked),
            )
            alias.symlink_to(owner, target_is_directory=True)
            ambiguous = [
                {"lexical": owner, "resolved": owner.resolve()},
                {"lexical": alias, "resolved": owner.resolve()},
            ]
            with (
                mock.patch.object(
                    CBM,
                    "worktree_entries",
                    return_value=ambiguous,
                ),
                self.assertRaisesRegex(
                    CBM.SafetyError,
                    "cannot identify one owning checkout",
                ),
            ):
                CBM.resolve_index_repository(linked, home=home)

    def test_git_timeout_fails_closed(self) -> None:
        with (
            mock.patch.object(
                CBM.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("git", 30),
            ),
            self.assertRaisesRegex(
                CBM.SafetyError,
                "timed out after 30 seconds",
            ),
        ):
            CBM.git(pathlib.Path("/repo"), "status")

    def test_resolve_index_cli_denial_exits_two(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(MODULE_PATH),
                "resolve-index",
                "/missing/repository",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("missing or not a directory", result.stderr)


class CloneHealthTests(unittest.TestCase):
    def test_git_boolean_forms_and_unrelated_valueless_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            config = repo / ".git/config"
            with config.open("a") as handle:
                handle.write('\n[feature]\n\toptional\n[remote "mirror"]\n\tpromisor =\n')
            self.assertTrue(CBM.clone_health(repo)["full"])
            with config.open("a") as handle:
                handle.write('\n[remote "Other"]\n\tpromisor\n')
            self.assertFalse(CBM.clone_health(repo)["full"])

    def test_full_clone_remains_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            self.assertEqual(
                CBM.clone_health(repo),
                {
                    "shallow": False,
                    "promisor": False,
                    "partial_filter": "",
                    "full": True,
                },
            )

    def test_non_origin_partial_clone_signals_are_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "extensions.partialClone",
                "upstream",
            )
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.upstream.promisor",
                "true",
            )
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.cache.partialCloneFilter",
                "blob:none",
            )
            health = CBM.clone_health(repo)
            self.assertTrue(health["promisor"])
            self.assertIn(
                "remote.cache.partialclonefilter=blob:none",
                health["partial_filter"],
            )
            self.assertFalse(health["full"])

    def test_case_distinct_remote_values_are_all_conservative(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.Alpha.promisor",
                "true",
            )
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.alpha.promisor",
                "false",
            )
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.alpha.partialCloneFilter",
                "blob:none",
            )
            health = CBM.clone_health(repo)
            self.assertTrue(health["promisor"])
            self.assertIn(
                "remote.alpha.partialclonefilter=blob:none",
                health["partial_filter"],
            )
            self.assertFalse(health["full"])

    def test_malformed_promisor_configuration_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory) / "repo"
            init_repo(repo)
            command(
                "git",
                "-C",
                str(repo),
                "config",
                "remote.mirror.promisor",
                "sometimes",
            )
            with self.assertRaisesRegex(
                CBM.SafetyError,
                "invalid clone configuration",
            ):
                CBM.clone_health(repo)



class ReservedCacheClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(dir=pathlib.Path.home())
        self.temp = pathlib.Path(self.temporary.name)
        self.home = self.temp / "home"
        self.cache = self.temp / "cache"
        self.home.mkdir()
        self.cache.mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def project(
        self,
        name: str,
        root: pathlib.Path,
        *,
        size_bytes: int = 1,
    ) -> dict[str, object]:
        return {
            "name": name,
            "root_path": str(root),
            "size_bytes": size_bytes,
            "nodes": 1,
            "edges": 1,
        }

    def manifest(
        self,
        projects: list[dict[str, object]],
        *,
        platform: str = "darwin",
    ) -> dict[str, object]:
        payload = CBM.build_manifest(
            projects=projects,
            cache_dir=self.cache,
            ephemeral_prefixes=[],
            home=self.home,
            platform=platform,
        )
        CBM.validate_manifest_relationships(payload)
        return payload

    def record(
        self,
        payload: dict[str, object],
        name: str,
    ) -> dict[str, object]:
        for collection in ("candidates", "protected"):
            for item in payload[collection]:
                if item["name"] == name:
                    return item
        raise AssertionError(name)

    def test_reserved_boundaries_and_exact_component_negatives(self) -> None:
        reserved = {
            "codex": self.home / ".codex" / "worktrees" / "gone",
            "gwt": self.home / "GIT" / "_Worktrees" / "gone",
            "component": self.temp / "repo" / ".worktrees" / "gone",
            "mixed": self.temp / "repo" / ".WorkTrees" / "gone",
        }
        lookalikes = {
            "codex-lookalike": self.home / ".codex" / "worktrees-copy" / "gone",
            "gwt-lookalike": self.home / "GIT" / "_WorktreesExtra" / "gone",
            "component-prefix": self.temp / "repo" / ".worktrees-copy" / "gone",
            "component-suffix": self.temp / "repo" / "x.worktrees" / "gone",
        }
        payload = self.manifest(
            [
                self.project(name, path)
                for name, path in {**reserved, **lookalikes}.items()
            ]
        )
        for name in reserved:
            self.assertEqual(
                self.record(payload, name)["reason"],
                "reserved_missing_root",
            )
        for name in lookalikes:
            self.assertEqual(
                self.record(payload, name)["reason"],
                "missing_root_outside_prefix",
            )
        self.assertEqual(payload["operational_preconditions"], [])

        linux = self.manifest(
            [self.project("mixed", reserved["mixed"])],
            platform="linux",
        )
        self.assertEqual(
            self.record(linux, "mixed")["reason"],
            "missing_root_outside_prefix",
        )
        tmp_evidence = CBM.reserved_path_evidence(
            [
                ("lexical_root", pathlib.Path("/tmp/example/repo")),
                ("resolved_root", pathlib.Path("/private/tmp/example/repo")),
            ],
            home=self.home,
            platform="darwin",
        )
        self.assertEqual(
            {
                (item["path_kind"], item["boundary"])
                for item in tmp_evidence
            },
            {
                ("lexical_root", "/tmp"),
                ("resolved_root", "/private/tmp"),
            },
        )

    def test_reserved_alias_and_linked_worktree_use_protected_owner(self) -> None:
        owner = self.temp / "owner"
        init_repo(owner)
        alias = self.home / "GIT" / "_Worktrees" / "alias"
        linked = self.home / ".codex" / "worktrees" / "linked"
        alias.parent.mkdir(parents=True)
        linked.parent.mkdir(parents=True)
        alias.symlink_to(owner, target_is_directory=True)
        command(
            "git",
            "-C",
            str(owner),
            "worktree",
            "add",
            "-q",
            "-b",
            "reserved-linked",
            str(linked),
        )
        payload = self.manifest(
            [
                self.project("owner", owner),
                self.project("alias", alias),
                self.project("linked", linked),
            ]
        )
        self.assertEqual(self.record(payload, "owner")["reason"], "canonical_root")
        self.assertEqual(
            self.record(payload, "alias")["reason"],
            "canonical_alias_duplicate",
        )
        self.assertEqual(
            self.record(payload, "linked")["reason"],
            "linked_worktree_duplicate",
        )
        for name in ("alias", "linked"):
            self.assertEqual(
                self.record(payload, name)["canonical_project"],
                "owner",
            )

    def test_alias_into_reserved_owner_and_shared_owner_are_independent(self) -> None:
        owner = self.home / ".codex" / "worktrees" / "owner"
        owner.parent.mkdir(parents=True)
        init_repo(owner)
        alias = self.temp / "safe-alias"
        alias.symlink_to(owner, target_is_directory=True)
        payload = self.manifest(
            [
                self.project("reserved-owner", owner),
                self.project("safe-alias", alias),
            ]
        )
        self.assertEqual(
            {
                item["name"]: item["reason"]
                for item in payload["candidates"]
            },
            {
                "reserved-owner": "reserved_live_root",
                "safe-alias": "reserved_live_root",
            },
        )
        self.assertFalse(payload["protected"])
        self.assertEqual(
            payload["operational_preconditions"],
            [CBM.RESERVED_ROOT_OPERATIONAL_PRECONDITION],
        )

    def test_reserved_live_full_shallow_promisor_and_partial_are_candidates(
        self,
    ) -> None:
        origin = self.temp / "origin"
        init_repo(origin)
        base = self.home / ".codex" / "worktrees"
        base.mkdir(parents=True)
        full = base / "full"
        shallow = base / "shallow"
        promisor = base / "promisor"
        partial = base / "partial"
        init_repo(full)
        command(
            "git",
            "clone",
            "-q",
            "--depth",
            "1",
            f"file://{origin}",
            str(shallow),
        )
        init_repo(promisor)
        command(
            "git",
            "-C",
            str(promisor),
            "config",
            "remote.origin.promisor",
            "true",
        )
        init_repo(partial)
        command(
            "git",
            "-C",
            str(partial),
            "config",
            "remote.origin.partialclonefilter",
            "blob:none",
        )
        payload = self.manifest(
            [
                self.project(name, path)
                for name, path in (
                    ("full", full),
                    ("shallow", shallow),
                    ("promisor", promisor),
                    ("partial", partial),
                )
            ]
        )
        self.assertEqual(
            {item["reason"] for item in payload["candidates"]},
            {"reserved_live_root"},
        )
        self.assertEqual(len(payload["candidates"]), 4)

    def test_reserved_bare_non_git_and_dangling_roots_block(self) -> None:
        base = self.home / ".codex" / "worktrees"
        base.mkdir(parents=True)
        bare = base / "bare.git"
        invalid = base / "invalid"
        dangling = base / "dangling"
        command("git", "init", "-q", "--bare", str(bare))
        invalid.mkdir()
        dangling.symlink_to(base / "missing-target", target_is_directory=True)
        payload = self.manifest(
            [
                self.project("bare", bare),
                self.project("invalid", invalid),
                self.project("dangling", dangling),
            ]
        )
        self.assertEqual(
            {item["reason"] for item in payload["protected"]},
            {"live_root_unmapped"},
        )
        self.assertEqual(
            {item["name"] for item in payload["blockers"]},
            {"bare", "invalid", "dangling"},
        )

    def test_external_unhealthy_owner_and_missing_graph_block_alias(self) -> None:
        origin = self.temp / "origin"
        init_repo(origin)
        shallow = self.temp / "shallow"
        promisor = self.temp / "promisor"
        partial = self.temp / "partial"
        command(
            "git",
            "clone",
            "-q",
            "--depth",
            "1",
            f"file://{origin}",
            str(shallow),
        )
        init_repo(promisor)
        command(
            "git",
            "-C",
            str(promisor),
            "config",
            "remote.origin.promisor",
            "true",
        )
        init_repo(partial)
        command(
            "git",
            "-C",
            str(partial),
            "config",
            "remote.origin.partialclonefilter",
            "blob:none",
        )
        aliases = []
        for name, owner in (
            ("shallow", shallow),
            ("promisor", promisor),
            ("partial", partial),
        ):
            alias = self.home / "GIT" / "_Worktrees" / name
            alias.parent.mkdir(parents=True, exist_ok=True)
            alias.symlink_to(owner, target_is_directory=True)
            aliases.append(alias)
            unhealthy = self.manifest(
                [
                    self.project(f"{name}-owner", owner),
                    self.project(f"{name}-alias", alias),
                ]
            )
            self.assertEqual(
                self.record(unhealthy, f"{name}-alias")["reason"],
                "canonical_clone_not_full",
            )

        missing = self.manifest([self.project("alias", aliases[0])])
        self.assertEqual(
            self.record(missing, "alias")["reason"],
            "missing_canonical_graph",
        )

    def test_named_partial_clone_remote_blocks_duplicate_deletion(self) -> None:
        owner = self.temp / "named-partial-owner"
        init_repo(owner)
        command(
            "git",
            "-C",
            str(owner),
            "config",
            "extensions.partialClone",
            "upstream",
        )
        command(
            "git",
            "-C",
            str(owner),
            "config",
            "remote.Upstream.promisor",
            "true",
        )
        command(
            "git",
            "-C",
            str(owner),
            "config",
            "remote.upstream.promisor",
            "false",
        )
        alias = self.home / "GIT" / "_Worktrees" / "named-partial"
        alias.parent.mkdir(parents=True)
        alias.symlink_to(owner, target_is_directory=True)
        payload = self.manifest(
            [
                self.project("owner", owner),
                self.project("alias", alias),
            ]
        )
        self.assertFalse(payload["candidates"])
        self.assertEqual(
            self.record(payload, "alias")["reason"],
            "canonical_clone_not_full",
        )
        self.assertIn(self.record(payload, "alias"), payload["blockers"])


    def test_nonreserved_sole_alias_stays_protected(self) -> None:
        owner = self.temp / "owner"
        alias = self.temp / "alias"
        init_repo(owner)
        alias.symlink_to(owner, target_is_directory=True)
        payload = self.manifest([self.project("alias", alias)])
        self.assertFalse(payload["candidates"])
        self.assertEqual(
            self.record(payload, "alias")["reason"],
            "canonical_root",
        )

    def test_reserved_missing_reappearance_and_ancestor_retarget_abort(self) -> None:
        direct = self.home / ".codex" / "worktrees" / "direct"
        direct.parent.mkdir(parents=True)
        direct_projects = [self.project("direct", direct)]
        direct_payload = self.manifest(direct_projects)
        direct_candidate = self.record(direct_payload, "direct")
        direct.mkdir()
        with self.assertRaisesRegex(
            CBM.SafetyError,
            "reserved missing root became live",
        ):
            CBM.revalidate_candidate(
                direct_candidate,
                direct_projects,
                [],
                home=self.home,
                platform="darwin",
            )

        target_a = self.temp / "target-a"
        target_b = self.temp / "target-b"
        target_a.mkdir()
        target_b.mkdir()
        ancestor = self.home / "GIT" / "_Worktrees" / "ancestor"
        ancestor.parent.mkdir(parents=True)
        ancestor.symlink_to(target_a, target_is_directory=True)
        missing = ancestor / "gone"
        projects = [self.project("retarget", missing)]
        payload = self.manifest(projects)
        candidate = self.record(payload, "retarget")
        ancestor.unlink()
        ancestor.symlink_to(target_b, target_is_directory=True)
        with self.assertRaisesRegex(
            CBM.SafetyError,
            "relationship changed",
        ):
            CBM.revalidate_candidate(
                candidate,
                projects,
                [],
                home=self.home,
                platform="darwin",
            )

    def test_reserved_live_canonical_and_common_dir_drift_abort(self) -> None:
        first = self.home / ".codex" / "worktrees" / "first"
        second = self.home / ".codex" / "worktrees" / "second"
        first.parent.mkdir(parents=True)
        init_repo(first)
        init_repo(second)
        alias = self.temp / "alias"
        alias.symlink_to(first, target_is_directory=True)
        projects = [self.project("alias", alias)]
        payload = self.manifest(projects)
        candidate = self.record(payload, "alias")
        alias.unlink()
        alias.symlink_to(second, target_is_directory=True)
        with self.assertRaises(CBM.SafetyError):
            CBM.revalidate_candidate(
                candidate,
                projects,
                [],
                home=self.home,
                platform="darwin",
            )

    def test_manifest_rejects_candidate_preservation_and_reason_tamper(
        self,
    ) -> None:
        owner = self.temp / "owner"
        init_repo(owner)
        alias = self.home / "GIT" / "_Worktrees" / "alias"
        alias.parent.mkdir(parents=True)
        alias.symlink_to(owner, target_is_directory=True)
        missing = self.home / ".codex" / "worktrees" / "missing"
        payload = self.manifest(
            [
                self.project("owner", owner),
                self.project("alias", alias),
                self.project("missing", missing),
            ]
        )
        alias_candidate = next(
            item for item in payload["candidates"] if item["name"] == "alias"
        )
        missing_candidate = next(
            item for item in payload["candidates"] if item["name"] == "missing"
        )
        alias_candidate["canonical_project"] = "missing"
        alias_candidate["canonical_project_root_path"] = missing_candidate[
            "root_path"
        ]
        alias_candidate["canonical_size_bytes"] = missing_candidate["size_bytes"]
        with self.assertRaisesRegex(
            CBM.SafetyError,
            "final protected canonical graph",
        ):
            CBM.validate_manifest_relationships(payload)

        clean = self.manifest([self.project("missing", missing)])
        clean["candidates"][0]["detail"] = "tampered"
        with self.assertRaisesRegex(
            CBM.SafetyError,
            "fields are invalid",
        ):
            CBM.validate_manifest_relationships(clean)

    def test_stale_schema_is_rejected(self) -> None:
        missing = self.home / ".codex" / "worktrees" / "missing"
        payload = self.manifest([self.project("missing", missing)])
        payload["schema_version"] = 1
        payload["manifest_digest"] = CBM.manifest_digest(payload)
        path = self.temp / "stale-manifest.json"
        path.write_text(json.dumps(payload))
        with self.assertRaisesRegex(
            CBM.SafetyError,
            "unsupported manifest schema",
        ):
            CBM.load_manifest(path)


class DatabaseValidationTests(unittest.TestCase):
    def test_uses_exact_immutable_read_only_uri(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = pathlib.Path(directory) / "project.db"
            size = sqlite_file(database)
            baseline = CBM.capture_cache_baseline(database, size)
            with mock.patch.object(
                CBM.sqlite3,
                "connect",
                wraps=sqlite3.connect,
            ) as connect:
                CBM.validate_database(database, baseline)

            encoded = urllib.parse.quote(str(database), safe="/")
            connect.assert_called_once_with(
                f"file:{encoded}?mode=ro&immutable=1",
                uri=True,
            )
            self.assertEqual(CBM.cache_fingerprint(database), baseline)

    def test_validation_core_does_not_probe_holders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = pathlib.Path(directory) / "project.db"
            size = sqlite_file(database)
            baseline = CBM.capture_cache_baseline(database, size)
            with (
                mock.patch.object(CBM, "run_holder_chunk") as holder_probe,
                mock.patch.object(
                    CBM.sqlite3,
                    "connect",
                    wraps=sqlite3.connect,
                ),
            ):
                CBM.validate_database(database, baseline)
            holder_probe.assert_not_called()

    def test_database_and_sidecar_mutation_during_validation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = pathlib.Path(directory)
            for suffix in ("", "-wal", "-shm"):
                with self.subTest(suffix=suffix):
                    database = temp / f"project{suffix or '-db'}.db"
                    size = sqlite_file(database)
                    target = pathlib.Path(f"{database}{suffix}")
                    if suffix == "-wal":
                        target.write_bytes(b"")
                    elif suffix == "-shm":
                        target.write_bytes(b"\0" * 32768)

                    real_connect = sqlite3.connect

                    def mutating_connect(*args, **kwargs):
                        connection = real_connect(*args, **kwargs)
                        real_execute = connection.execute

                        class Connection:
                            def execute(self, statement):
                                cursor = real_execute(statement)
                                metadata = target.stat()
                                os.utime(
                                    target,
                                    ns=(
                                        metadata.st_atime_ns,
                                        metadata.st_mtime_ns + 1_000_000_000,
                                    ),
                                )
                                return cursor

                            def close(self):
                                connection.close()

                        return Connection()

                    with (
                        mock.patch.object(
                            CBM.sqlite3,
                            "connect",
                            side_effect=mutating_connect,
                        ),
                        self.assertRaisesRegex(
                            CBM.SafetyError,
                            "fingerprint changed during validation",
                        ),
                    ):
                        baseline = CBM.capture_cache_baseline(database, size)
                        CBM.validate_database(database, baseline)


class HolderSweepTests(unittest.TestCase):
    def test_inventory_and_chunks_preserve_candidate_path_and_unicode_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            candidates = [
                {"name": "fixture-z"},
                {"name": "fixture-é"},
            ]
            fingerprints = {}
            for candidate in candidates:
                database = cache / f"{candidate['name']}.db"
                fingerprints[candidate["name"]] = {
                    database.name: {"size": 1},
                    f"{database.name}-wal": {"size": 0},
                    f"{database.name}-shm": {"size": 1},
                }

            inventory = CBM.holder_inventory(
                cache_dir=cache,
                candidates=candidates,
                fingerprints=fingerprints,
            )
            self.assertEqual(
                [
                    (item["candidate"], item["kind"])
                    for item in inventory
                ],
                [
                    ("fixture-z", "db"),
                    ("fixture-z", "wal"),
                    ("fixture-z", "shm"),
                    ("fixture-é", "db"),
                    ("fixture-é", "wal"),
                    ("fixture-é", "shm"),
                ],
            )
            self.assertEqual(
                CBM.lsof_argv_cost(inventory[3]["path"]),
                len(os.fsencode(inventory[3]["path"]))
                + 1
                + CBM.struct.calcsize("P"),
            )

            base_cost = sum(
                CBM.lsof_argv_cost(value)
                for value in (
                    "/usr/sbin/lsof",
                    "-nP",
                    "-F0pfn",
                    "-f",
                    "--",
                )
            ) + CBM.struct.calcsize("P")
            budget = (
                base_cost
                + CBM.lsof_argv_cost(inventory[0]["path"])
                + CBM.lsof_argv_cost(inventory[1]["path"])
            )
            chunks = CBM.chunk_holder_inventory(
                "/usr/sbin/lsof",
                inventory,
                budget=budget,
            )
            self.assertEqual(
                [
                    (item["candidate"], item["kind"])
                    for chunk in chunks
                    for item in chunk
                ],
                [
                    ("fixture-z", "db"),
                    ("fixture-z", "wal"),
                    ("fixture-z", "shm"),
                    ("fixture-é", "db"),
                    ("fixture-é", "wal"),
                    ("fixture-é", "shm"),
                ],
            )
            self.assertEqual(
                [
                    (item["candidate"], item["kind"])
                    for item in chunks[0]
                ],
                [("fixture-z", "db"), ("fixture-z", "wal")],
            )

    def test_cache_path_count_mismatch_fails_before_external_operations(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            database = cache / "fixture.db"
            candidate = {"name": "fixture", "size_bytes": 1}
            baseline = {
                database.name: {"size": 1},
                f"{database.name}-wal": None,
                f"{database.name}-shm": None,
            }
            path_counts = {
                "shorter": [database, pathlib.Path(f"{database}-wal")],
                "longer": [
                    database,
                    pathlib.Path(f"{database}-wal"),
                    pathlib.Path(f"{database}-shm"),
                    pathlib.Path(f"{database}-extra"),
                ],
            }
            for name, paths in path_counts.items():
                with (
                    self.subTest(name=name),
                    mock.patch.object(CBM, "list_projects", return_value=[]),
                    mock.patch.object(CBM, "validate_snapshot"),
                    mock.patch.object(CBM, "revalidate_candidate"),
                    mock.patch.object(
                        CBM,
                        "capture_cache_baseline",
                        return_value=baseline,
                    ),
                    mock.patch.object(CBM, "cache_paths", return_value=paths),
                    mock.patch.object(
                        CBM,
                        "lsof_binary",
                        return_value="/usr/sbin/lsof",
                    ),
                    mock.patch.object(CBM, "run_holder_sweep") as holder_sweep,
                    mock.patch.object(CBM, "validate_database") as sqlite_check,
                    mock.patch.object(CBM.subprocess, "Popen") as delete_process,
                    self.assertRaisesRegex(
                        CBM.SafetyError,
                        f"expected 3 paths, got {len(paths)}",
                    ),
                ):
                    CBM.preflight_candidates(
                        binary="codebase-memory-mcp",
                        cache_dir=cache,
                        candidates=[candidate],
                        expected_snapshot=[],
                        prefixes=[],
                        lsof_timeout_seconds=300,
                    )
                holder_sweep.assert_not_called()
                sqlite_check.assert_not_called()
                delete_process.assert_not_called()

    def test_nul_lsof_output_attributes_multiple_paths_and_pids(self) -> None:
        inventory = [
            {"candidate": "first", "kind": "db", "path": "/cache/first.db"},
            {"candidate": "second", "kind": "shm", "path": "/cache/second.db-shm"},
        ]
        holders = CBM.parse_lsof_holders(
            (
                b"p12\0\nf3\0n/cache/first.db\0\n"
                b"p34\0\nf7\0n/cache/second.db-shm\0\n"
            ),
            inventory,
        )
        self.assertEqual(
            holders,
            [
                {**inventory[0], "pid": "12"},
                {**inventory[1], "pid": "34"},
            ],
        )
        with (
            mock.patch.object(
                CBM.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    ["lsof"],
                    0,
                    stdout=(
                        b"p12\0f3\0n/cache/first.db\0\n"
                        b"p34\0f7\0n/cache/second.db-shm\0"
                    ),
                    stderr=b"",
                ),
            ),
            self.assertRaises(CBM.SafetyError) as raised,
        ):
            CBM.run_holder_chunk(
                "/usr/sbin/lsof",
                inventory,
                timeout_seconds=300,
            )
        message = str(raised.exception)
        self.assertIn("candidate=first kind=db path=/cache/first.db pid=12", message)
        self.assertIn(
            "candidate=second kind=shm path=/cache/second.db-shm pid=34",
            message,
        )

    def test_lsof_failures_are_closed_without_retry(self) -> None:
        inventory = [
            {"candidate": "first", "kind": "db", "path": "/cache/first.db"}
        ]
        cases = {
            "other-exit": (
                subprocess.CompletedProcess(
                    ["lsof"], 2, stdout=b"", stderr=b"failed"
                ),
                "holder sweep failed",
            ),
            "signal": (
                subprocess.CompletedProcess(
                    ["lsof"], -9, stdout=b"", stderr=b""
                ),
                "exit -9",
            ),
            "success-without-rows": (
                subprocess.CompletedProcess(
                    ["lsof"], 0, stdout=b"", stderr=b""
                ),
                "success without a mapped holder",
            ),
            "incomplete": (
                subprocess.CompletedProcess(
                    ["lsof"], 0, stdout=b"p12\0f3\0", stderr=b""
                ),
                "incomplete file record",
            ),
            "unmapped": (
                subprocess.CompletedProcess(
                    ["lsof"],
                    0,
                    stdout=b"p12\0f3\0n/cache/other.db\0",
                    stderr=b"",
                ),
                "unmapped cache path",
            ),
            "no-match-stdout": (
                subprocess.CompletedProcess(
                    ["lsof"], 1, stdout=b"unexpected", stderr=b""
                ),
                "malformed holder output",
            ),
            "no-match-stderr": (
                subprocess.CompletedProcess(
                    ["lsof"], 1, stdout=b"", stderr=b"warning"
                ),
                "holder sweep failed",
            ),
        }
        for name, (result, message) in cases.items():
            with self.subTest(name=name):
                with (
                    mock.patch.object(
                        CBM.subprocess,
                        "run",
                        return_value=result,
                    ) as run_lsof,
                    self.assertRaisesRegex(CBM.SafetyError, message),
                ):
                    CBM.run_holder_chunk(
                        "/usr/sbin/lsof",
                        inventory,
                        timeout_seconds=300,
                    )
                run_lsof.assert_called_once()

        clean = subprocess.CompletedProcess(
            ["lsof"], 1, stdout=b"", stderr=b""
        )
        with mock.patch.object(
            CBM.subprocess,
            "run",
            return_value=clean,
        ) as run_lsof:
            CBM.run_holder_chunk(
                "/usr/sbin/lsof",
                inventory,
                timeout_seconds=300,
            )
        run_lsof.assert_called_once_with(
            [
                "/usr/sbin/lsof",
                "-nP",
                "-F0pfn",
                "-f",
                "--",
                "/cache/first.db",
            ],
            check=False,
            capture_output=True,
            timeout=300,
        )

    def test_lsof_binary_ignores_environment_override(self) -> None:
        inventory = [
            {"candidate": "first", "kind": "db", "path": "/cache/first.db"}
        ]
        clean = subprocess.CompletedProcess(
            ["lsof"], 1, stdout=b"", stderr=b""
        )
        with (
            mock.patch.dict(
                os.environ,
                {"CBM_LSOF_BIN": "/tmp/malicious-lsof"},
            ),
            mock.patch.object(
                CBM.pathlib.Path,
                "is_file",
                return_value=True,
            ),
            mock.patch.object(CBM.os, "access", return_value=True),
            mock.patch.object(
                CBM.subprocess,
                "run",
                return_value=clean,
            ) as run_lsof,
        ):
            lsof = CBM.lsof_binary()
            CBM.run_holder_chunk(
                lsof,
                inventory,
                timeout_seconds=300,
            )

        self.assertEqual(lsof, "/usr/sbin/lsof")
        self.assertEqual(
            run_lsof.call_args.args[0][0],
            "/usr/sbin/lsof",
        )

        holder_on_rc1 = subprocess.CompletedProcess(
            ["lsof"],
            1,
            stdout=b"p12\0f3\0n/cache/first.db\0",
            stderr=b"warning",
        )
        with (
            mock.patch.object(
                CBM.subprocess,
                "run",
                return_value=holder_on_rc1,
            ),
            self.assertRaisesRegex(CBM.SafetyError, "project DB is held"),
        ):
            CBM.run_holder_chunk(
                "/usr/sbin/lsof",
                inventory,
                timeout_seconds=300,
            )

        exceptional = {
            "timeout": (
                subprocess.TimeoutExpired("lsof", 300),
                "timed out",
            ),
            "e2big": (
                OSError(errno.E2BIG, "argument list too long"),
                "argv limit",
            ),
        }
        for name, (error, message) in exceptional.items():
            with self.subTest(name=name):
                with (
                    mock.patch.object(
                        CBM.subprocess,
                        "run",
                        side_effect=error,
                    ) as run_lsof,
                    self.assertRaisesRegex(CBM.SafetyError, message),
                ):
                    CBM.run_holder_chunk(
                        "/usr/sbin/lsof",
                        inventory,
                        timeout_seconds=300,
                    )
                run_lsof.assert_called_once()

    def test_all_before_chunks_precede_sqlite_and_after_chunks_follow_close(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            candidates = []
            for name in ("first", "second"):
                path = cache / f"{name}.db"
                size = sqlite_file(path)
                candidates.append(
                    {
                        "name": name,
                        "root_path": f"/missing/{name}",
                        "size_bytes": size,
                    }
                )
            chunks = [
                [{"candidate": "first", "kind": "db", "path": "/first"}],
                [{"candidate": "second", "kind": "db", "path": "/second"}],
            ]
            events = []

            def holder(chunk_lsof, chunk, *, timeout_seconds):
                self.assertEqual(chunk_lsof, "/usr/sbin/lsof")
                self.assertEqual(timeout_seconds, 300)
                events.append(f"lsof:{chunk[0]['candidate']}")

            def validate(path, baseline):
                self.assertEqual(
                    CBM.cache_fingerprint(path),
                    baseline,
                )
                events.append(f"sqlite:{path.stem}")

            with (
                mock.patch.object(CBM, "list_projects", return_value=[]),
                mock.patch.object(CBM, "validate_snapshot"),
                mock.patch.object(CBM, "revalidate_candidate"),
                mock.patch.object(
                    CBM,
                    "lsof_binary",
                    return_value="/usr/sbin/lsof",
                ),
                mock.patch.object(
                    CBM,
                    "chunk_holder_inventory",
                    return_value=chunks,
                ),
                mock.patch.object(CBM, "run_holder_chunk", side_effect=holder),
                mock.patch.object(CBM, "validate_database", side_effect=validate),
            ):
                CBM.preflight_candidates(
                    binary="codebase-memory-mcp",
                    cache_dir=cache,
                    candidates=candidates,
                    expected_snapshot=[],
                    prefixes=[],
                    lsof_timeout_seconds=300,
                )

            self.assertEqual(
                events,
                [
                    "lsof:first",
                    "lsof:second",
                    "sqlite:first",
                    "sqlite:second",
                    "lsof:first",
                    "lsof:second",
                ],
            )

    def test_later_before_holder_prevents_all_sqlite_opens(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            database = cache / "first.db"
            candidate = {
                "name": "first",
                "root_path": "/missing/first",
                "size_bytes": sqlite_file(database),
            }
            chunks = [
                [{"candidate": "first", "kind": "db", "path": "/first"}],
                [{"candidate": "first", "kind": "shm", "path": "/first-shm"}],
            ]
            with (
                mock.patch.object(CBM, "list_projects", return_value=[]),
                mock.patch.object(CBM, "validate_snapshot"),
                mock.patch.object(CBM, "revalidate_candidate"),
                mock.patch.object(
                    CBM,
                    "lsof_binary",
                    return_value="/usr/sbin/lsof",
                ),
                mock.patch.object(
                    CBM,
                    "chunk_holder_inventory",
                    return_value=chunks,
                ),
                mock.patch.object(
                    CBM,
                    "run_holder_chunk",
                    side_effect=[
                        None,
                        CBM.SafetyError("project DB is held"),
                    ],
                ),
                mock.patch.object(CBM, "validate_database") as validate,
                self.assertRaisesRegex(CBM.SafetyError, "project DB is held"),
            ):
                CBM.preflight_candidates(
                    binary="codebase-memory-mcp",
                    cache_dir=cache,
                    candidates=[candidate],
                    expected_snapshot=[],
                    prefixes=[],
                    lsof_timeout_seconds=300,
                )
            validate.assert_not_called()


class DeletionBatchTests(unittest.TestCase):
    def test_batches_preserve_manifest_order_max_eight_and_argv_budget(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            candidates = []
            fingerprints = {}
            for index in range(17):
                name = f"fixture-{index:02d}"
                path = cache / f"{name}.db"
                size = sqlite_file(path)
                candidate = {
                    "name": name,
                    "size_bytes": size,
                    "reason": "ephemeral_missing_root",
                }
                candidates.append(candidate)
                fingerprints[name] = CBM.capture_cache_baseline(path, size)

            batches = CBM.deletion_candidate_batches(
                lsof="/usr/sbin/lsof",
                cache_dir=cache,
                candidates=candidates,
                fingerprints=fingerprints,
            )
            self.assertEqual([len(batch) for batch in batches], [8, 8, 1])
            self.assertEqual(
                [
                    candidate["name"]
                    for batch in batches
                    for candidate in batch
                ],
                [candidate["name"] for candidate in candidates],
            )

            first_inventory = CBM.holder_inventory(
                cache_dir=cache,
                candidates=[candidates[0]],
                fingerprints=fingerprints,
            )
            one_candidate_budget = (
                sum(
                    CBM.lsof_argv_cost(value)
                    for value in CBM.lsof_command_prefix("/usr/sbin/lsof")
                )
                + CBM.struct.calcsize("P")
                + sum(
                    CBM.lsof_argv_cost(item["path"])
                    for item in first_inventory
                )
            )
            budget_batches = CBM.deletion_candidate_batches(
                lsof="/usr/sbin/lsof",
                cache_dir=cache,
                candidates=candidates[:2],
                fingerprints=fingerprints,
                budget=one_candidate_budget,
            )
            self.assertEqual([len(batch) for batch in budget_batches], [1, 1])

    def test_spawn_failure_drains_launched_child_and_reports_partial_state(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            candidates = []
            fingerprints = {}
            for name in ("first", "second"):
                path = cache / f"{name}.db"
                size = sqlite_file(path)
                candidate = {
                    "name": name,
                    "root_path": f"/missing/{name}",
                    "size_bytes": size,
                    "reason": "ephemeral_missing_root",
                }
                candidates.append(candidate)
                fingerprints[name] = CBM.capture_cache_baseline(path, size)

            class Process:
                returncode = 0

                def __init__(self):
                    self.communicated = False

                def poll(self):
                    return self.returncode if self.communicated else None

                def communicate(self, timeout=None):
                    self.communicated = True
                    (cache / "first.db").unlink()
                    return b"", b""

                def terminate(self):
                    self.returncode = -15

                def kill(self):
                    self.returncode = -9

            process = Process()
            second_registered = {
                "name": "second",
                "root_path": "/missing/second",
                "size_bytes": candidates[1]["size_bytes"],
            }
            with (
                mock.patch.object(
                    CBM,
                    "list_projects",
                    side_effect=[[], [], [second_registered]],
                ) as list_projects,
                mock.patch.object(CBM, "validate_snapshot"),
                mock.patch.object(CBM, "revalidate_candidate"),
                mock.patch.object(CBM, "run_holder_chunk"),
                mock.patch.object(
                    CBM.subprocess,
                    "Popen",
                    side_effect=[
                        process,
                        OSError(errno.EMFILE, "too many open files"),
                    ],
                ) as popen,
                self.assertRaises(CBM.DeleteBatchError) as raised,
            ):
                CBM.execute_delete_batch(
                    binary="codebase-memory-mcp",
                    lsof="/usr/sbin/lsof",
                    lsof_timeout_seconds=300,
                    cache_dir=cache,
                    candidates=candidates,
                    fingerprints=fingerprints,
                    expected_snapshot=[],
                    prefixes=[],
                )

            report = raised.exception.report
            self.assertTrue(process.communicated)
            self.assertEqual(list_projects.call_count, 3)
            self.assertEqual(
                [
                    json.loads(call.args[0][3])["project"]
                    for call in popen.call_args_list
                ],
                ["first", "second"],
            )
            self.assertEqual(
                [item["name"] for item in report["launched"]],
                ["first"],
            )
            self.assertEqual(
                [item["name"] for item in report["verified_deleted"]],
                ["first"],
            )
            self.assertEqual(
                [item["name"] for item in report["failed"]],
                ["second"],
            )

    def test_batch_timeout_terminates_only_owned_child_and_reports_ambiguous(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = pathlib.Path(directory)
            path = cache / "first.db"
            size = sqlite_file(path)
            candidate = {
                "name": "first",
                "root_path": "/missing/first",
                "size_bytes": size,
                "reason": "ephemeral_missing_root",
            }
            fingerprint = CBM.capture_cache_baseline(path, size)

            class Process:
                returncode = None

                def __init__(self):
                    self.calls = 0
                    self.terminated = False
                    self.killed = False

                def poll(self):
                    return self.returncode

                def communicate(self, timeout=None):
                    self.calls += 1
                    if self.calls == 1:
                        raise subprocess.TimeoutExpired("delete", timeout)
                    self.returncode = -15
                    return b"", b""

                def terminate(self):
                    self.terminated = True

                def kill(self):
                    self.killed = True
                    self.returncode = -9

            process = Process()
            registered = {
                "name": "first",
                "root_path": "/missing/first",
                "size_bytes": size,
            }
            with (
                mock.patch.object(
                    CBM,
                    "list_projects",
                    side_effect=[[], [], [registered]],
                ),
                mock.patch.object(CBM, "validate_snapshot"),
                mock.patch.object(CBM, "revalidate_candidate"),
                mock.patch.object(CBM, "run_holder_chunk"),
                mock.patch.object(
                    CBM.subprocess,
                    "Popen",
                    return_value=process,
                ),
                mock.patch.object(
                    CBM.time,
                    "monotonic",
                    side_effect=[0, 0, 0, 0, 700, 700],
                ),
                self.assertRaises(CBM.DeleteBatchError) as raised,
            ):
                CBM.execute_delete_batch(
                    binary="codebase-memory-mcp",
                    lsof="/usr/sbin/lsof",
                    lsof_timeout_seconds=300,
                    cache_dir=cache,
                    candidates=[candidate],
                    fingerprints={"first": fingerprint},
                    expected_snapshot=[],
                    prefixes=[],
                )

            report = raised.exception.report
            self.assertTrue(process.terminated)
            self.assertFalse(process.killed)
            self.assertEqual(
                [item["name"] for item in report["ambiguous"]],
                ["first"],
            )


class CacheManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(dir=pathlib.Path.home())
        self.temp = pathlib.Path(self.temporary.name)
        self.main = self.temp / "main"
        self.worktree = self.temp / "worktree"
        self.cache = self.temp / "cache"
        self.state = self.temp / "projects.json"
        self.deleted = self.temp / "deleted.jsonl"
        self.events = self.temp / "events"
        self.lsof_calls = self.temp / "lsof-calls.jsonl"
        self.manifest = self.temp / "manifest.json"
        self.bin = self.temp / "bin"
        self.bin.mkdir()
        self.cache.mkdir()
        init_repo(self.main)
        command(
            "git",
            "-C",
            str(self.main),
            "worktree",
            "add",
            "-q",
            "-b",
            "feature",
            str(self.worktree),
        )
        self.main_name = "fixture-main"
        self.worktree_name = "fixture-worktree"
        main_size = sqlite_file(self.cache / f"{self.main_name}.db")
        worktree_size = sqlite_file(self.cache / f"{self.worktree_name}.db")
        self.projects = [
            {
                "name": self.main_name,
                "root_path": str(self.main),
                "size_bytes": main_size,
                "nodes": 1,
                "edges": 1,
            },
            {
                "name": self.worktree_name,
                "root_path": str(self.worktree),
                "size_bytes": worktree_size,
                "nodes": 1,
                "edges": 1,
            },
        ]
        self.write_projects(self.projects)
        fake_cbm = self.bin / "codebase-memory-mcp"
        fake_cbm.write_text(
            """#!/usr/bin/env python3
import fcntl, json, os, pathlib, sys, time
state = pathlib.Path(os.environ["FAKE_CBM_STATE"])
events = pathlib.Path(os.environ["FAKE_EVENTS"])
def event(value):
    with events.open("a") as handle:
        handle.write(value + "\\n")
def update_active(delta):
    active_path = pathlib.Path(os.environ["FAKE_CBM_ACTIVE"])
    maximum_path = pathlib.Path(os.environ["FAKE_CBM_MAX_ACTIVE"])
    lock_path = pathlib.Path(f"{active_path}.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        active = int(active_path.read_text()) if active_path.exists() else 0
        active += delta
        active_path.write_text(str(active))
        maximum = int(maximum_path.read_text()) if maximum_path.exists() else 0
        maximum_path.write_text(str(max(maximum, active)))
        return active
def current_maximum():
    active_path = pathlib.Path(os.environ["FAKE_CBM_ACTIVE"])
    maximum_path = pathlib.Path(os.environ["FAKE_CBM_MAX_ACTIVE"])
    lock_path = pathlib.Path(f"{active_path}.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return int(maximum_path.read_text()) if maximum_path.exists() else 0
if sys.argv[1:] == ["--version"]:
    print("codebase-memory-mcp " + os.environ.get("FAKE_CBM_VERSION", "0.10.8"))
    raise SystemExit(0)
if sys.argv[1:3] == ["cli", "list_projects"]:
    payload = json.loads(state.read_text())
    event("list_projects")
    calls = pathlib.Path(os.environ["FAKE_CBM_LIST_CALLS"])
    call = int(calls.read_text()) if calls.exists() else 0
    calls.write_text(str(call + 1))
    if os.environ.get("FAKE_CBM_MUTATE_ON_LIST_CALL") == str(call + 1):
        with pathlib.Path(os.environ["FAKE_CBM_MUTATE_PATH"]).open("ab") as handle:
            handle.write(b"x")
    print(json.dumps({"projects": payload}))
    raise SystemExit(0)
if sys.argv[1:3] == ["cli", "delete_project"]:
    name = json.loads(sys.argv[3])["project"]
    event(f"delete-start:{name}")
    deleted = pathlib.Path(os.environ["FAKE_CBM_DELETED"])
    with deleted.open("a") as handle:
        handle.write(json.dumps({"project": name}) + "\\n")
    update_active(1)
    try:
        target = int(os.environ.get("FAKE_CBM_WAIT_FOR_ACTIVE", "0"))
        wait_deadline = time.monotonic() + 20
        while target:
            maximum = current_maximum()
            if maximum >= target:
                break
            if time.monotonic() >= wait_deadline:
                print("active barrier timed out", file=sys.stderr)
                raise SystemExit(3)
            time.sleep(0.01)
        if os.environ.get("FAKE_CBM_DELETE_TIMEOUT") == name:
            time.sleep(30)
        delay = float(os.environ.get("FAKE_CBM_DELETE_SLEEP", "0"))
        if delay:
            time.sleep(delay)
        if os.environ.get("FAKE_CBM_DELETE_FAIL") == name:
            print(f"forced delete failure: {name}", file=sys.stderr)
            raise SystemExit(1)
        lock_path = pathlib.Path(f"{state}.lock")
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = json.loads(state.read_text())
            if os.environ.get("FAKE_CBM_RETAIN_NAME") != name:
                state.write_text(
                    json.dumps([item for item in current if item["name"] != name])
                )
        database = pathlib.Path(os.environ["CBM_CACHE_DIR"]) / f"{name}.db"
        for suffix in ("", "-wal", "-shm"):
            pathlib.Path(f"{database}{suffix}").unlink(missing_ok=True)
        residue_name = os.environ.get("FAKE_CBM_RESIDUE_NAME")
        if not residue_name or residue_name == name:
            for suffix in os.environ.get("FAKE_CBM_RESIDUE_SUFFIXES", "").split(","):
                if suffix:
                    pathlib.Path(f"{database}-{suffix}").write_bytes(b"residue")
            if os.environ.get("FAKE_CBM_RESIDUE_DB") == "1":
                database.write_bytes(b"residue")
        raise SystemExit(0)
    finally:
        update_active(-1)
        event(f"delete-end:{name}")
raise SystemExit(2)
"""
        )
        fake_cbm.chmod(0o755)
        fake_lsof = self.bin / "lsof"
        fake_lsof.write_text(
            """#!/usr/bin/env python3
import json, os, pathlib, sys
state = pathlib.Path(os.environ["FAKE_LSOF_STATE"])
call = int(state.read_text()) if state.exists() else 0
state.write_text(str(call + 1))
with pathlib.Path(os.environ["FAKE_EVENTS"]).open("a") as handle:
    handle.write("lsof\\n")
paths = sys.argv[sys.argv.index("--") + 1:]
calls = pathlib.Path(os.environ["FAKE_LSOF_CALLS"])
with calls.open("a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_LSOF_MUTATE_ON_CALL") == str(call + 1):
    target = pathlib.Path(os.environ["FAKE_LSOF_MUTATE_PATH"])
    action = os.environ.get("FAKE_LSOF_MUTATE_ACTION", "append")
    if action == "create":
        target.write_bytes(b"")
    elif action == "mkdir":
        target.mkdir(parents=True)
    elif action == "remove":
        target.unlink()
    elif action == "touch":
        metadata = target.stat()
        os.utime(
            target,
            ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000_000),
        )
    else:
        with target.open("ab") as handle:
            handle.write(b"x")
statuses = os.environ.get("FAKE_LSOF_STATUSES")
if statuses:
    values = [int(value) for value in statuses.split(",")]
    status = values[min(call, len(values) - 1)]
else:
    status = int(os.environ.get("FAKE_LSOF_STATUS", "1"))
holder_call = os.environ.get("FAKE_LSOF_HOLDER_ON_CALL")
if (
    status == 0
    or os.environ.get("FAKE_LSOF_EMIT_HOLDER") == "1"
    or holder_call == str(call + 1)
):
    holders = json.loads(os.environ.get("FAKE_LSOF_HOLDERS", "null"))
    if holders is None:
        holders = [{"pid": "123", "path": paths[0]}]
    output = bytearray()
    for descriptor, holder in enumerate(holders, start=3):
        output.extend(
            f"p{holder['pid']}\\0f{descriptor}\\0n{holder['path']}\\0".encode()
        )
    sys.stdout.buffer.write(output)
raise SystemExit(status)
"""
        )
        fake_lsof.chmod(0o755)
        self.helper_harness = self.temp / "cache-helper-harness.py"
        self.helper_harness.write_text(
            """#!/usr/bin/env python3
import importlib.util
import pathlib
import sys

module_path = pathlib.Path(sys.argv[1])
lsof_path = sys.argv[2]
spec = importlib.util.spec_from_file_location("cache_helper_under_test", module_path)
if spec is None or spec.loader is None:
    raise RuntimeError(f"cannot load {module_path}")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.LSOF_PATH = lsof_path
sys.argv = [str(module_path), *sys.argv[3:]]
raise SystemExit(module.main())
"""
        )
        self.environment = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_CBM_STATE": str(self.state),
            "FAKE_CBM_DELETED": str(self.deleted),
            "FAKE_CBM_ACTIVE": str(self.temp / "active"),
            "FAKE_CBM_MAX_ACTIVE": str(self.temp / "max-active"),
            "FAKE_EVENTS": str(self.events),
            "FAKE_CBM_LIST_CALLS": str(self.temp / "list-calls"),
            "FAKE_LSOF_CALLS": str(self.lsof_calls),
            "FAKE_LSOF_STATE": str(self.temp / "lsof-state"),
            "CBM_CACHE_DIR": str(self.cache),
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_projects(self, projects: list[dict[str, object]]) -> None:
        self.state.write_text(json.dumps(projects))

    def run_script(
        self, *args: str, check: bool = True, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), *args],
            check=check,
            capture_output=True,
            text=True,
            env=env or self.environment,
        )

    def run_helper(
        self, *args: str, check: bool = True, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        command_name = {"cache-audit": "audit", "cache-prune": "prune"}[args[0]]
        return subprocess.run(
            [
                sys.executable,
                str(self.helper_harness),
                str(MODULE_PATH),
                str(self.bin / "lsof"),
                command_name,
                *args[1:],
            ],
            check=check,
            capture_output=True,
            text=True,
            env=env or self.environment,
        )

    def audit(self, *extra: str) -> None:
        self.run_helper(
            "cache-audit",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            *extra,
        )

    def apply(
        self,
        *,
        check: bool = True,
        env: dict[str, str] | None = None,
        allow_blocked: bool = False,
        protect: tuple[str, ...] = (),
        lsof_timeout: int | None = None,
    ):
        args = [
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--apply",
        ]
        if allow_blocked:
            args.append("--allow-blocked-manifest")
        if lsof_timeout is not None:
            args.extend(("--lsof-timeout-seconds", str(lsof_timeout)))
        for name in protect:
            args.extend(("--protect-candidate", name))
        return self.run_helper(
            *args,
            check=check,
            env=env,
        )

    def rewrite_manifest(self, payload: dict[str, object]) -> None:
        payload["manifest_digest"] = CBM.manifest_digest(payload)
        self.manifest.write_text(json.dumps(payload))

    def add_ephemeral_candidate(self, name: str) -> pathlib.Path:
        missing = self.temp / "ephemeral" / name
        self.projects.append(
            {
                "name": name,
                "root_path": str(missing),
                "size_bytes": sqlite_file(self.cache / f"{name}.db"),
                "nodes": 1,
                "edges": 1,
            }
        )
        self.write_projects(self.projects)
        return missing

    def qualify_wal_projects(self, *, adr_name: str | None = None) -> dict[str, str]:
        for project in self.projects:
            name = project["name"]
            project["size_bytes"] = wal_project(
                self.cache / f"{name}.db", name, project["root_path"], adr=name == adr_name
            )
        self.write_projects(self.projects)
        return {**self.environment, "FAKE_CBM_VERSION": "0.12.1"}

    def test_immutable_prune_leaves_wal_indexes_unchanged_until_native_delete(self) -> None:
        ephemeral = "fixture-extra"
        self.add_ephemeral_candidate(ephemeral)
        environment = self.qualify_wal_projects()
        activity = self.cache / "activity.db"
        sqlite_file(activity)
        activity_wal = pathlib.Path(f"{activity}-wal")
        activity_wal.write_bytes(b"protected activity")
        empty = self.cache / "empty.db"
        with sqlite3.connect(empty) as connection:
            connection.execute("CREATE TABLE projects (name TEXT, root_path TEXT)")
            connection.execute("INSERT INTO projects VALUES ('fixture::missed', '/missing')")
        connection.close()
        empty_fingerprint = CBM.cache_fingerprint(empty)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        paths = {
            project["name"]: self.cache / f"{project['name']}.db"
            for project in self.projects
        }
        baseline = {name: CBM.cache_fingerprint(path) for name, path in paths.items()}
        calls = pathlib.Path(environment["FAKE_CBM_LIST_CALLS"])
        audit_calls = calls.read_text()
        dry_run = self.run_helper(
            "cache-prune", "--manifest", str(self.manifest), env=environment
        )
        self.assertFalse(json.loads(dry_run.stdout)["applied"])
        self.assertEqual(
            {name: CBM.cache_fingerprint(path) for name, path in paths.items()}, baseline
        )

        result = self.apply(env=environment, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        applied = json.loads(result.stdout)
        self.assertEqual(
            {entry["name"] for entry in applied["verified_deleted"]},
            {ephemeral, self.worktree_name},
        )
        self.assertEqual(calls.read_text(), audit_calls)
        self.assertEqual(
            CBM.cache_fingerprint(paths[self.main_name]), baseline[self.main_name]
        )
        self.assertEqual(activity_wal.read_bytes(), b"protected activity")
        self.assertEqual(CBM.cache_fingerprint(empty), empty_fingerprint)
        for name in (ephemeral, self.worktree_name):
            CBM.require_cache_absent(paths[name])

    def test_immutable_prune_stops_on_mismatched_internal_identity(self) -> None:
        environment = self.qualify_wal_projects()
        self.audit()
        path = self.cache / f"{self.worktree_name}.db"
        renamed = self.cache / "alias.db"
        renamed.write_bytes(path.read_bytes())
        result = self.apply(env=environment, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("identity does not match the deletion path", result.stderr)
        self.assertFalse(self.deleted.exists())

    def assert_immutable_noop_prune(self, *, protect: tuple[str, ...] = ()) -> None:
        environment = self.qualify_wal_projects()
        self.audit()
        paths = [self.cache / f"{project['name']}.db" for project in self.projects]
        baseline = {path.name: CBM.cache_fingerprint(path) for path in paths}
        calls = pathlib.Path(environment["FAKE_CBM_LIST_CALLS"])
        audit_calls = calls.read_text()
        environment.update(
            CBM_CACHE_DIR=str(self.temp / "other-native-cache"),
            FAKE_CBM_MUTATE_ON_LIST_CALL=str(int(audit_calls) + 1),
            FAKE_CBM_MUTATE_PATH=f"{paths[0]}-shm",
        )
        for apply in (False, True):
            args = [
                "cache-prune", "--manifest", str(self.manifest),
                "--cache-dir", str(self.cache),
            ]
            for name in protect:
                args.extend(("--protect-candidate", name))
            if apply:
                args.append("--apply")
            result = self.run_helper(*args, env=environment, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["applied"], apply)
            self.assertEqual(calls.read_text(), audit_calls)
            self.assertEqual(
                {path.name: CBM.cache_fingerprint(path) for path in paths}, baseline
            )
            self.assertFalse(self.deleted.exists())
            self.assertFalse(self.lsof_calls.exists())

    def test_immutable_prune_all_protected_keeps_inventory_read_only(self) -> None:
        self.assert_immutable_noop_prune(protect=(self.worktree_name,))

    def test_immutable_prune_without_candidates_still_checks_live_inventory(self) -> None:
        self.projects = [self.projects[0]]
        (self.cache / f"{self.worktree_name}.db").unlink()
        self.write_projects(self.projects)
        self.assert_immutable_noop_prune()
        connection = sqlite3.connect(self.cache / f"{self.main_name}.db")
        try:
            connection.execute("UPDATE projects SET root_path = '/changed-root'")
            connection.commit()
        finally:
            connection.close()
        result = self.apply(
            env={**self.environment, "FAKE_CBM_VERSION": "0.12.1"}, check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest drift", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_immutable_prune_checks_holders_before_reading_registry(self) -> None:
        environment = {**self.qualify_wal_projects(), "FAKE_LSOF_STATUS": "0"}
        self.audit()
        path = self.cache / f"{self.worktree_name}.db"
        (self.cache / "alias.db").write_bytes(path.read_bytes())
        result = self.apply(env=environment, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project DB is held", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_immutable_prune_preserves_inline_adr(self) -> None:
        environment = self.qualify_wal_projects(adr_name=self.worktree_name)
        self.audit()
        result = self.apply(env=environment, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("contains ADR content", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_immutable_prune_still_blocks_sidecar_drift_during_final_holder_sweep(self) -> None:
        environment = self.qualify_wal_projects()
        self.audit()
        sidecar = self.cache / f"{self.worktree_name}.db-shm"
        result = self.apply(
            env={
                **environment,
                "FAKE_LSOF_MUTATE_ON_CALL": "3",
                "FAKE_LSOF_MUTATE_PATH": str(sidecar),
                "FAKE_LSOF_MUTATE_ACTION": "touch",
            },
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during final holder sweep", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_prune_rejects_unqualified_delete_version_or_cache(self) -> None:
        environment = self.qualify_wal_projects()
        self.audit()
        cases = (
            ({"FAKE_CBM_VERSION": "9.9.9"}, "unsupported codebase-memory-mcp"),
            ({"CBM_CACHE_DIR": str(self.temp / "other")}, "set CBM_CACHE_DIR"),
        )
        for overrides, reason in cases:
            with self.subTest(reason=reason):
                result = self.apply(env={**environment, **overrides}, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertFalse(self.deleted.exists())

    def test_prune_is_dry_run_by_default(self) -> None:
        self.audit()
        result = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
        )
        self.assertFalse(self.deleted.exists())
        payload = json.loads(result.stdout)
        self.assertFalse(payload["applied"])
        self.assertEqual(payload["preflighted"], 1)
        self.assertEqual(payload["lsof_timeout_seconds"], 300)

    def test_prune_lsof_timeout_override_and_range(self) -> None:
        self.audit()
        result = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--lsof-timeout-seconds",
            "45",
        )
        self.assertEqual(
            json.loads(result.stdout)["lsof_timeout_seconds"],
            45,
        )
        for value in ("29", "901", "not-a-number"):
            with self.subTest(value=value):
                invalid = self.run_helper(
                    "cache-prune",
                    "--manifest",
                    str(self.manifest),
                    "--cache-dir",
                    str(self.cache),
                    "--lsof-timeout-seconds",
                    value,
                    check=False,
                )
                self.assertEqual(invalid.returncode, 2)
                self.assertIn("--lsof-timeout-seconds", invalid.stderr)

    def test_unchanged_manifest_applies_through_delete_project(self) -> None:
        self.audit()
        result = self.apply()
        payload = json.loads(result.stdout)
        self.assertEqual(payload["deleted"][0]["name"], self.worktree_name)
        self.assertEqual(
            [item["name"] for item in payload["launched"]],
            [self.worktree_name],
        )
        self.assertEqual(
            [item["name"] for item in payload["verified_deleted"]],
            [self.worktree_name],
        )
        self.assertEqual(payload["failed"], [])
        self.assertEqual(payload["ambiguous"], [])
        self.assertEqual(payload["lsof_timeout_seconds"], 300)
        self.assertEqual(
            json.loads(self.deleted.read_text().strip())["project"],
            self.worktree_name,
        )
        remaining = json.loads(self.state.read_text())
        self.assertEqual([item["name"] for item in remaining], [self.main_name])
        self.assertFalse((self.cache / f"{self.worktree_name}.db").exists())
        events = self.events.read_text().splitlines()
        delete_index = events.index(f"delete-start:{self.worktree_name}")
        self.assertEqual(events[delete_index - 2 : delete_index], [
            "lsof",
            "list_projects",
        ])

    def test_successful_holder_call_counts_match_batch_contract(self) -> None:
        self.audit()
        dry_run = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
        )
        self.assertEqual(json.loads(dry_run.stdout)["preflighted"], 1)
        self.assertEqual(
            int(pathlib.Path(self.environment["FAKE_LSOF_STATE"]).read_text()),
            2,
        )
        calls = [
            json.loads(line)
            for line in self.lsof_calls.read_text().splitlines()
        ]
        self.assertTrue(
            all(
                call[:4] == ["-nP", "-F0pfn", "-f", "--"]
                for call in calls
            )
        )
        self.assertEqual(
            calls[0][4:],
            [
                str(
                    self.cache.resolve()
                    / f"{self.worktree_name}.db"
                )
            ],
        )

        pathlib.Path(self.environment["FAKE_LSOF_STATE"]).unlink()
        self.lsof_calls.unlink()
        applied = self.apply()
        self.assertEqual(
            [item["name"] for item in json.loads(applied.stdout)["deleted"]],
            [self.worktree_name],
        )
        self.assertEqual(
            int(pathlib.Path(self.environment["FAKE_LSOF_STATE"]).read_text()),
            3,
        )

    def test_apply_uses_two_batch_sweeps_plus_one_probe_per_candidate(self) -> None:
        name = "fixture-z-ephemeral"
        self.add_ephemeral_candidate(name)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        result = self.apply()
        self.assertEqual(
            [item["name"] for item in json.loads(result.stdout)["deleted"]],
            [self.worktree_name, name],
        )
        self.assertEqual(
            int(pathlib.Path(self.environment["FAKE_LSOF_STATE"]).read_text()),
            3,
        )

    def test_eight_candidates_launch_before_wait_with_max_eight_active(
        self,
    ) -> None:
        for index in range(7):
            self.add_ephemeral_candidate(f"fixture-a-{index}")
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        manifest = json.loads(self.manifest.read_text())
        expected_names = [
            item["name"] for item in manifest["candidates"]
        ]
        environment = {
            **self.environment,
            "FAKE_CBM_WAIT_FOR_ACTIVE": "8",
        }

        result = self.apply(check=False, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            [item["name"] for item in payload["launched"]],
            expected_names,
        )
        self.assertEqual(
            int(
                pathlib.Path(
                    self.environment["FAKE_CBM_MAX_ACTIVE"]
                ).read_text()
            ),
            8,
        )
        events = self.events.read_text().splitlines()
        starts = [
            index
            for index, event in enumerate(events)
            if event.startswith("delete-start:")
        ]
        ends = [
            index
            for index, event in enumerate(events)
            if event.startswith("delete-end:")
        ]
        self.assertEqual(len(starts), 8)
        self.assertLess(max(starts), min(ends))

    def test_next_batch_waits_for_previous_verification(self) -> None:
        for index in range(8):
            self.add_ephemeral_candidate(f"fixture-a-{index}")
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        manifest = json.loads(self.manifest.read_text())
        expected_names = [
            item["name"] for item in manifest["candidates"]
        ]
        environment = {
            **self.environment,
            "FAKE_CBM_WAIT_FOR_ACTIVE": "8",
        }

        result = self.apply(check=False, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            [item["name"] for item in payload["verified_deleted"]],
            expected_names,
        )
        events = self.events.read_text().splitlines()
        next_start = events.index(f"delete-start:{expected_names[8]}")
        prior_end = max(
            index
            for index, event in enumerate(events[:next_start])
            if event.startswith("delete-end:")
        )
        self.assertIn(
            "list_projects",
            events[prior_end + 1 : next_start],
        )
        self.assertEqual(events[next_start - 2 : next_start], [
            "lsof",
            "list_projects",
        ])

    def test_sidecar_holder_blocks_final_batch_before_any_launch(self) -> None:
        name = "fixture-z-ephemeral"
        self.add_ephemeral_candidate(name)
        database = self.cache / f"{name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        sidecar.write_bytes(b"\0" * 32768)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        environment = {
            **self.environment,
            "FAKE_LSOF_HOLDER_ON_CALL": "3",
            "FAKE_LSOF_HOLDERS": json.dumps(
                [{"pid": "321", "path": str(sidecar.resolve())}]
            ),
        }

        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"candidate={name} kind=shm", result.stderr)
        self.assertFalse(self.deleted.exists())
        self.assertFalse(
            any(
                event.startswith("delete-start:")
                for event in self.events.read_text().splitlines()
            )
        )

    def test_sidecar_drift_during_final_lsof_blocks_all_launches(self) -> None:
        name = "fixture-z-ephemeral"
        self.add_ephemeral_candidate(name)
        database = self.cache / f"{name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        sidecar.write_bytes(b"\0" * 32768)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        environment = {
            **self.environment,
            "FAKE_LSOF_MUTATE_ON_CALL": "3",
            "FAKE_LSOF_MUTATE_PATH": str(sidecar),
            "FAKE_LSOF_MUTATE_ACTION": "touch",
        }

        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during final holder sweep", result.stderr)
        self.assertFalse(self.deleted.exists())
        self.assertFalse(
            any(
                event.startswith("delete-start:")
                for event in self.events.read_text().splitlines()
            )
        )

    def test_future_reserved_relationship_drift_after_final_lsof_blocks_batch(
        self,
    ) -> None:
        for index in range(8):
            self.add_ephemeral_candidate(f"fixture-a-{index}")
        with tempfile.TemporaryDirectory(
            prefix="cbm-reserved-",
            dir="/tmp",
        ) as reserved_directory:
            missing = pathlib.Path(reserved_directory) / "gone"
            name = "fixture-z-reserved"
            self.projects.append(
                {
                    "name": name,
                    "root_path": str(missing),
                    "size_bytes": sqlite_file(self.cache / f"{name}.db"),
                    "nodes": 1,
                    "edges": 1,
                }
            )
            self.write_projects(self.projects)
            self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
            manifest = json.loads(self.manifest.read_text())
            self.assertEqual(
                next(
                    item
                    for item in manifest["candidates"]
                    if item["name"] == name
                )["reason"],
                "reserved_missing_root",
            )
            environment = {
                **self.environment,
                "FAKE_LSOF_MUTATE_ON_CALL": "3",
                "FAKE_LSOF_MUTATE_PATH": str(missing),
                "FAKE_LSOF_MUTATE_ACTION": "mkdir",
            }

            result = self.apply(check=False, env=environment)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("reserved missing root became live", result.stderr)
            self.assertFalse(self.deleted.exists())
            self.assertFalse(
                any(
                    event.startswith("delete-start:")
                    for event in self.events.read_text().splitlines()
                )
            )

    def test_nonzero_in_first_batch_drains_and_stops_future_batches(self) -> None:
        for index in range(8):
            self.add_ephemeral_candidate(f"fixture-a-{index}")
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        manifest = json.loads(self.manifest.read_text())
        names = [item["name"] for item in manifest["candidates"]]
        failed_name = names[0]
        future_name = names[8]
        environment = {
            **self.environment,
            "FAKE_CBM_DELETE_FAIL": failed_name,
            "FAKE_CBM_WAIT_FOR_ACTIVE": "8",
        }

        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"delete_project failed for {failed_name}", result.stderr)
        launched = [
            json.loads(line)["project"]
            for line in self.deleted.read_text().splitlines()
        ]
        self.assertEqual(set(launched), set(names[:8]))
        self.assertNotIn(future_name, launched)
        remaining = {
            item["name"] for item in json.loads(self.state.read_text())
        }
        self.assertIn(failed_name, remaining)
        self.assertIn(future_name, remaining)
        self.assertTrue(
            set(names[1:8]).isdisjoint(remaining)
        )

    def test_symlink_named_graph_is_a_guarded_alias_duplicate(self) -> None:
        alias = self.temp / "legacy-home" / "repo"
        alias.parent.mkdir()
        alias.symlink_to(self.main, target_is_directory=True)
        alias_name = "fixture-legacy-alias"
        alias_size = sqlite_file(self.cache / f"{alias_name}.db")
        self.projects.append(
            {
                "name": alias_name,
                "root_path": str(alias),
                "size_bytes": alias_size,
                "nodes": 1,
                "edges": 1,
            }
        )
        self.write_projects(self.projects)

        self.audit()
        payload = json.loads(self.manifest.read_text())
        alias_candidate = next(
            item
            for item in payload["candidates"]
            if item["name"] == alias_name
        )
        self.assertEqual(alias_candidate["reason"], "canonical_alias_duplicate")
        self.assertEqual(alias_candidate["canonical_project"], self.main_name)

        result = self.apply()
        deleted = json.loads(result.stdout)["deleted"]
        self.assertIn(alias_name, [item["name"] for item in deleted])
        self.assertIn(
            self.main_name,
            [item["name"] for item in json.loads(self.state.read_text())],
        )

    def test_only_symlink_named_graph_is_preserved(self) -> None:
        alias = self.temp / "legacy-home" / "repo"
        alias.parent.mkdir()
        alias.symlink_to(self.main, target_is_directory=True)
        alias_name = "fixture-legacy-alias"
        self.projects = [
            {
                "name": alias_name,
                "root_path": str(alias),
                "size_bytes": sqlite_file(self.cache / f"{alias_name}.db"),
                "nodes": 1,
                "edges": 1,
            }
        ]
        self.write_projects(self.projects)
        self.audit()
        payload = json.loads(self.manifest.read_text())
        self.assertFalse(payload["candidates"])
        self.assertEqual(payload["protected"][0]["reason"], "canonical_root")

    def test_modified_manifest_is_rejected(self) -> None:
        self.audit()
        payload = json.loads(self.manifest.read_text())
        payload["candidates"][0]["size_bytes"] += 1
        self.manifest.write_text(json.dumps(payload))
        result = self.apply(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest digest mismatch", result.stderr)

    def test_held_database_stops_preflight_without_delete(self) -> None:
        self.audit()
        environment = {**self.environment, "FAKE_LSOF_STATUS": "0"}
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project DB is held", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_manifest_write_ignores_precreated_temporary_symlink(self) -> None:
        victim = self.temp / "victim"
        victim.write_text("untouched\n")
        manifest = self.temp / "manifest.json"
        predictable = self.temp / ".manifest.json.fixed.tmp"
        predictable.symlink_to(victim)
        payload = {"proof": True}

        with mock.patch.object(
            CBM.secrets,
            "token_hex",
            side_effect=("fixed", "fresh"),
        ):
            CBM.write_manifest(manifest, payload)

        self.assertEqual(victim.read_text(), "untouched\n")
        self.assertEqual(json.loads(manifest.read_text()), payload)
        self.assertTrue(predictable.is_symlink())


    def test_manifest_cli_rejects_final_symlink_without_touching_victim(self) -> None:
        victim = self.temp / "victim"
        victim.write_text("untouched\n")
        self.manifest.symlink_to(victim)

        result = self.run_helper(
            "cache-audit",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest path must not be a symlink", result.stderr)
        self.assertEqual(victim.read_text(), "untouched\n")
        self.assertTrue(self.manifest.is_symlink())


    def test_manifest_write_rejects_shared_output_parent(self) -> None:
        shared = self.temp / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        try:
            with self.assertRaisesRegex(
                CBM.SafetyError,
                "owner-controlled",
            ):
                CBM.write_manifest(shared / "manifest.json", {"proof": True})
            self.assertFalse((shared / "manifest.json").exists())
        finally:
            shared.chmod(0o700)


    def test_holder_after_validation_stops_preflight_without_delete(self) -> None:
        self.audit()
        environment = {
            **self.environment,
            "FAKE_LSOF_STATUSES": "1,0",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project DB is held", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_clean_wal_mode_database_passes_repeatedly_without_sidecars(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        connection = sqlite3.connect(database)
        try:
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
        finally:
            connection.close()
        self.assertEqual(mode, ("wal",))
        sidecars = (
            pathlib.Path(f"{database}-wal"),
            pathlib.Path(f"{database}-shm"),
        )
        self.assertFalse(any(path.exists() for path in sidecars))
        self.projects[1]["size_bytes"] = database.stat().st_size
        self.write_projects(self.projects)
        self.audit()

        for _ in range(2):
            result = self.run_helper(
                "cache-prune",
                "--manifest",
                str(self.manifest),
                "--cache-dir",
                str(self.cache),
            )
            self.assertEqual(json.loads(result.stdout)["preflighted"], 1)
            self.assertFalse(any(path.exists() for path in sidecars))
        self.assertFalse(self.deleted.exists())

    def test_zero_wal_and_stable_shm_pass_unchanged(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        pathlib.Path(f"{database}-wal").write_bytes(b"")
        pathlib.Path(f"{database}-shm").write_bytes(b"\0" * 32768)
        before = CBM.cache_fingerprint(database)
        self.audit()

        for _ in range(2):
            result = self.run_helper(
                "cache-prune",
                "--manifest",
                str(self.manifest),
                "--cache-dir",
                str(self.cache),
            )
            self.assertEqual(json.loads(result.stdout)["preflighted"], 1)
            self.assertEqual(CBM.cache_fingerprint(database), before)
        first_call = json.loads(self.lsof_calls.read_text().splitlines()[0])
        self.assertEqual(
            first_call[4:],
            [
                str(database.resolve()),
                str(pathlib.Path(f"{database}-wal").resolve()),
                str(pathlib.Path(f"{database}-shm").resolve()),
            ],
        )
        self.assertFalse(self.deleted.exists())

    def test_absent_sidecar_created_during_before_sweep_fails(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        self.audit()
        environment = {
            **self.environment,
            "FAKE_LSOF_MUTATE_ON_CALL": "1",
            "FAKE_LSOF_MUTATE_PATH": str(sidecar),
            "FAKE_LSOF_MUTATE_ACTION": "create",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during the before-holder sweep", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_existing_sidecar_metadata_drift_during_before_sweep_fails(
        self,
    ) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        sidecar.write_bytes(b"\0" * 32768)
        self.audit()
        environment = {
            **self.environment,
            "FAKE_LSOF_MUTATE_ON_CALL": "1",
            "FAKE_LSOF_MUTATE_PATH": str(sidecar),
            "FAKE_LSOF_MUTATE_ACTION": "touch",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during the before-holder sweep", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_existing_sidecar_removed_during_after_sweep_fails(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        sidecar.write_bytes(b"\0" * 32768)
        self.audit()
        environment = {
            **self.environment,
            "FAKE_LSOF_MUTATE_ON_CALL": "2",
            "FAKE_LSOF_MUTATE_PATH": str(sidecar),
            "FAKE_LSOF_MUTATE_ACTION": "remove",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during the after-holder sweep", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_nonzero_orphan_wal_stops_before_delete(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        pathlib.Path(f"{database}-wal").write_bytes(b"orphan")
        self.audit()
        result = self.apply(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project WAL is nonzero", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_sidecar_symlink_or_nonregular_file_stops_before_delete(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        target = self.temp / "sidecar-target"
        target.write_bytes(b"target")
        self.audit()

        for suffix in ("-wal", "-shm"):
            sidecar = pathlib.Path(f"{database}{suffix}")
            with self.subTest(suffix=suffix, kind="symlink"):
                sidecar.symlink_to(target)
                result = self.apply(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("non-regular or symlinked", result.stderr)
                self.assertFalse(self.deleted.exists())
                sidecar.unlink()
            with self.subTest(suffix=suffix, kind="directory"):
                sidecar.mkdir()
                result = self.apply(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("non-regular or symlinked", result.stderr)
                self.assertFalse(self.deleted.exists())
                sidecar.rmdir()

    def test_corrupt_later_candidate_stops_preflight_without_delete(self) -> None:
        name = "fixture-z-corrupt"
        self.add_ephemeral_candidate(name)
        corrupt = self.cache / f"{name}.db"
        size = corrupt.stat().st_size
        corrupt.write_bytes(b"x" * size)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        result = self.apply(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("corrupt", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_protect_candidate_rejects_duplicate_unknown_and_non_candidate(self) -> None:
        self.audit()
        cases = {
            "duplicate": (
                (self.worktree_name, self.worktree_name),
                "duplicate --protect-candidate",
            ),
            "unknown": (("fixture-missing",), "unknown --protect-candidate"),
            "non-candidate": (
                (self.main_name,),
                "not a manifest candidate",
            ),
        }
        for name, (protected, message) in cases.items():
            with self.subTest(name=name):
                result = self.apply(
                    check=False,
                    protect=protected,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.deleted.exists())

    def test_protected_candidates_follow_manifest_order(self) -> None:
        first_name = "fixture-a-protected"
        last_name = "fixture-z-protected"
        first_root = self.add_ephemeral_candidate(first_name)
        last_root = self.add_ephemeral_candidate(last_name)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))

        dry_run = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--protect-candidate",
            last_name,
            "--protect-candidate",
            first_name,
        )
        payload = json.loads(dry_run.stdout)
        self.assertEqual(
            [item["name"] for item in payload["runtime_protected"]],
            [first_name, last_name],
        )

        first_root.mkdir(parents=True)
        last_root.mkdir(parents=True)
        applied = self.apply(
            check=False,
            protect=(last_name, first_name),
        )
        self.assertNotEqual(applied.returncode, 0)
        self.assertIn(first_name, applied.stderr)
        self.assertNotIn(last_name, applied.stderr)
        self.assertFalse(self.deleted.exists())

    def test_all_candidates_can_be_protected_on_apply(self) -> None:
        self.audit()
        before_projects = self.state.read_text()
        database = self.cache / f"{self.worktree_name}.db"
        before_cache = CBM.cache_fingerprint(database)

        applied = self.apply(protect=(self.worktree_name,))
        payload = json.loads(applied.stdout)

        self.assertTrue(payload["applied"])
        self.assertEqual(payload["eligible_candidates"], 0)
        self.assertEqual(payload["eligible_candidate_bytes"], 0)
        self.assertEqual(payload["preflighted"], 0)
        self.assertEqual(payload["preflighted_bytes"], 0)
        self.assertEqual(payload["deleted"], [])
        self.assertEqual(payload["deleted_bytes"], 0)
        self.assertEqual(
            [item["name"] for item in payload["runtime_protected"]],
            [self.worktree_name],
        )
        self.assertEqual(self.state.read_text(), before_projects)
        self.assertEqual(CBM.cache_fingerprint(database), before_cache)
        self.assertFalse(self.deleted.exists())
        self.assertFalse(
            pathlib.Path(self.environment["FAKE_LSOF_STATE"]).exists()
        )
        self.assertFalse(self.lsof_calls.exists())

    def test_protected_corrupt_candidate_leaves_exact_data_untouched(self) -> None:
        corrupt_name = "fixture-a-corrupt"
        clean_name = "fixture-z-clean"
        self.add_ephemeral_candidate(corrupt_name)
        self.add_ephemeral_candidate(clean_name)
        corrupt_database = self.cache / f"{corrupt_name}.db"
        corrupt_database.write_bytes(b"x" * corrupt_database.stat().st_size)
        pathlib.Path(f"{corrupt_database}-wal").write_bytes(b"orphan")
        pathlib.Path(f"{corrupt_database}-shm").write_bytes(b"\0" * 32768)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        manifest = json.loads(self.manifest.read_text())
        corrupt_candidate = next(
            item
            for item in manifest["candidates"]
            if item["name"] == corrupt_name
        )
        eligible = [
            item
            for item in manifest["candidates"]
            if item["name"] != corrupt_name
        ]
        before = CBM.cache_fingerprint(corrupt_database)
        expected_summary = {
            "candidates": len(manifest["candidates"]),
            "candidate_bytes": sum(
                item["size_bytes"] for item in manifest["candidates"]
            ),
            "manifest_candidates": len(manifest["candidates"]),
            "manifest_candidate_bytes": sum(
                item["size_bytes"] for item in manifest["candidates"]
            ),
            "eligible_candidates": len(eligible),
            "eligible_candidate_bytes": sum(
                item["size_bytes"] for item in eligible
            ),
            "preflighted": len(eligible),
            "preflighted_bytes": sum(item["size_bytes"] for item in eligible),
            "runtime_protected": [
                {
                    "name": corrupt_name,
                    "reason": corrupt_candidate["reason"],
                    "bytes": corrupt_candidate["size_bytes"],
                }
            ],
            "runtime_protected_bytes": corrupt_candidate["size_bytes"],
        }

        dry_run = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--protect-candidate",
            corrupt_name,
        )
        dry_payload = json.loads(dry_run.stdout)
        for key, value in expected_summary.items():
            self.assertEqual(dry_payload[key], value)
        self.assertFalse(self.deleted.exists())
        self.assertEqual(CBM.cache_fingerprint(corrupt_database), before)

        applied = self.apply(protect=(corrupt_name,))
        applied_payload = json.loads(applied.stdout)
        for key, value in expected_summary.items():
            self.assertEqual(applied_payload[key], value)
        self.assertEqual(
            [item["name"] for item in applied_payload["deleted"]],
            [self.worktree_name, clean_name],
        )
        remaining = {
            item["name"] for item in json.loads(self.state.read_text())
        }
        self.assertEqual(remaining, {self.main_name, corrupt_name})
        self.assertEqual(CBM.cache_fingerprint(corrupt_database), before)
        lsof_argv = [
            argument
            for line in self.lsof_calls.read_text().splitlines()
            for argument in json.loads(line)
        ]
        self.assertFalse(
            any(corrupt_name in argument for argument in lsof_argv)
        )

    def test_protected_ephemeral_root_reappearing_fails(self) -> None:
        name = "fixture-protected-ephemeral"
        missing = self.add_ephemeral_candidate(name)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        missing.mkdir(parents=True)
        result = self.apply(check=False, protect=(name,))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ephemeral root became live", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_protected_candidate_classification_drift_fails(self) -> None:
        self.audit()
        command(
            "git",
            "-C",
            str(self.main),
            "worktree",
            "remove",
            "--force",
            str(self.worktree),
        )
        command("git", "clone", "-q", str(self.main), str(self.worktree))
        result = self.apply(
            check=False,
            protect=(self.worktree_name,),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate canonical root changed", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_project_snapshot_change_stops_apply(self) -> None:
        self.audit()
        changed = json.loads(self.state.read_text())
        changed[1]["size_bytes"] += 1
        self.write_projects(changed)
        result = self.apply(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest drift", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_reappeared_ephemeral_root_stops_preflight_without_delete(self) -> None:
        missing = self.add_ephemeral_candidate("fixture-z-ephemeral")
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        missing.mkdir(parents=True)
        result = self.apply(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ephemeral root became live", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_missing_live_root_and_canonical_root_stop_apply(self) -> None:
        for removed in ("worktree", "main"):
            with self.subTest(removed=removed):
                self.audit()
                target = self.worktree if removed == "worktree" else self.main
                renamed = target.with_name(f"{target.name}.moved")
                target.rename(renamed)
                try:
                    result = self.apply(check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(self.deleted.exists())
                finally:
                    renamed.rename(target)

    def test_clone_health_change_stops_preflight_without_delete(self) -> None:
        self.audit()
        command(
            "git",
            "-C",
            str(self.main),
            "config",
            "remote.origin.promisor",
            "true",
        )
        try:
            result = self.apply(check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("canonical clone is not full", result.stderr)
            self.assertFalse(self.deleted.exists())
        finally:
            command(
                "git",
                "-C",
                str(self.main),
                "config",
                "--unset",
                "remote.origin.promisor",
            )

    def test_protection_does_not_bypass_eligible_holder(self) -> None:
        protected = "fixture-protected"
        self.add_ephemeral_candidate(protected)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        environment = {**self.environment, "FAKE_LSOF_STATUS": "0"}
        result = self.apply(
            check=False,
            env=environment,
            protect=(protected,),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project DB is held", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_protection_does_not_bypass_eligible_wal(self) -> None:
        protected = "fixture-protected"
        self.add_ephemeral_candidate(protected)
        database = self.cache / f"{self.worktree_name}.db"
        pathlib.Path(f"{database}-wal").write_bytes(b"orphan")
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        result = self.apply(check=False, protect=(protected,))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project WAL is nonzero", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_protection_does_not_bypass_eligible_clone_health(self) -> None:
        protected = "fixture-protected"
        self.add_ephemeral_candidate(protected)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        command(
            "git",
            "-C",
            str(self.main),
            "config",
            "remote.origin.promisor",
            "true",
        )
        try:
            result = self.apply(check=False, protect=(protected,))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("canonical clone is not full", result.stderr)
            self.assertFalse(self.deleted.exists())
        finally:
            command(
                "git",
                "-C",
                str(self.main),
                "config",
                "--unset",
                "remote.origin.promisor",
            )

    def test_protection_does_not_bypass_eligible_canonical_mapping(self) -> None:
        protected = "fixture-protected"
        self.add_ephemeral_candidate(protected)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        command(
            "git",
            "-C",
            str(self.main),
            "worktree",
            "remove",
            "--force",
            str(self.worktree),
        )
        command("git", "clone", "-q", str(self.main), str(self.worktree))
        result = self.apply(check=False, protect=(protected,))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate canonical root changed", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_protection_does_not_bypass_snapshot_drift(self) -> None:
        protected = "fixture-protected"
        self.add_ephemeral_candidate(protected)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        changed = json.loads(self.state.read_text())
        next(
            item for item in changed if item["name"] == self.worktree_name
        )["size_bytes"] += 1
        self.write_projects(changed)
        result = self.apply(check=False, protect=(protected,))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest drift", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_holder_opened_after_final_revalidation_stops_before_delete(self) -> None:
        self.audit()
        environment = {
            **self.environment,
            "FAKE_LSOF_STATUSES": "1,1,0",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project DB is held", result.stderr)
        self.assertIn("already_deleted=[]", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_fingerprint_change_after_preflight_stops_before_delete(self) -> None:
        self.audit()
        list_calls = pathlib.Path(self.environment["FAKE_CBM_LIST_CALLS"])
        list_calls.write_text("0")
        environment = {
            **self.environment,
            "FAKE_CBM_MUTATE_ON_LIST_CALL": "3",
            "FAKE_CBM_MUTATE_PATH": str(
                self.cache / f"{self.worktree_name}.db"
            ),
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fingerprint changed", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_fingerprint_change_during_final_relationship_scan_stops_batch(
        self,
    ) -> None:
        self.audit()
        list_calls = pathlib.Path(self.environment["FAKE_CBM_LIST_CALLS"])
        list_calls.write_text("0")
        environment = {
            **self.environment,
            "FAKE_CBM_MUTATE_ON_LIST_CALL": "4",
            "FAKE_CBM_MUTATE_PATH": str(
                self.cache / f"{self.worktree_name}.db"
            ),
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "fingerprint changed during final relationship revalidation",
            result.stderr,
        )
        self.assertIn("already_deleted=[]", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_sidecar_change_after_preflight_stops_before_delete(self) -> None:
        database = self.cache / f"{self.worktree_name}.db"
        sidecar = pathlib.Path(f"{database}-shm")
        sidecar.write_bytes(b"\0" * 32768)
        self.audit()
        list_calls = pathlib.Path(self.environment["FAKE_CBM_LIST_CALLS"])
        list_calls.write_text("0")
        environment = {
            **self.environment,
            "FAKE_CBM_MUTATE_ON_LIST_CALL": "3",
            "FAKE_CBM_MUTATE_PATH": str(sidecar),
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fingerprint changed", result.stderr)
        self.assertFalse(self.deleted.exists())

    def test_delete_failure_reports_prior_deletion(self) -> None:
        failing = "fixture-z-delete-fail"
        self.add_ephemeral_candidate(failing)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        environment = {
            **self.environment,
            "FAKE_CBM_DELETE_FAIL": failing,
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("delete_project failed", result.stderr)
        self.assertIn(
            f'already_deleted=["{self.worktree_name}"]',
            result.stderr,
        )

    def test_database_and_sidecar_residue_stop_apply(self) -> None:
        self.audit()
        environment = {
            **self.environment,
            "FAKE_CBM_RESIDUE_DB": "1",
            "FAKE_CBM_RESIDUE_SUFFIXES": "wal,shm",
        }
        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project cache residue remains", result.stderr)
        self.assertIn('"verified_deleted":[]', result.stderr)
        database = self.cache / f"{self.worktree_name}.db"
        residue = (
            database,
            pathlib.Path(f"{database}-wal"),
            pathlib.Path(f"{database}-shm"),
        )
        for path in residue:
            self.assertTrue(path.exists())

    def test_retained_registration_drains_batch_and_reports_failure(self) -> None:
        name = "fixture-z-clean"
        self.add_ephemeral_candidate(name)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        environment = {
            **self.environment,
            "FAKE_CBM_RETAIN_NAME": self.worktree_name,
            "FAKE_CBM_WAIT_FOR_ACTIVE": "2",
        }

        result = self.apply(check=False, env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            f"deleted project remains registered: {self.worktree_name}",
            result.stderr,
        )
        self.assertIn('"verified_deleted":[', result.stderr)
        remaining = {
            item["name"] for item in json.loads(self.state.read_text())
        }
        self.assertIn(self.worktree_name, remaining)
        self.assertNotIn(name, remaining)
        events = self.events.read_text().splitlines()
        self.assertIn(f"delete-end:{self.worktree_name}", events)
        self.assertIn(f"delete-end:{name}", events)

    def test_ephemeral_prefix_guards_missing_roots(self) -> None:
        missing = self.temp / "ephemeral" / "gone"
        name = "fixture-ephemeral"
        size = sqlite_file(self.cache / f"{name}.db")
        self.projects.append(
            {
                "name": name,
                "root_path": str(missing),
                "size_bytes": size,
                "nodes": 1,
                "edges": 1,
            }
        )
        self.write_projects(self.projects)
        self.audit("--ephemeral-prefix", str(self.temp / "ephemeral"))
        payload = json.loads(self.manifest.read_text())
        self.assertIn(name, [item["name"] for item in payload["candidates"]])

        unsafe = self.run_helper(
            "cache-audit",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--ephemeral-prefix",
            "/",
            check=False,
        )
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn("unsafe ephemeral prefix", unsafe.stderr)

    def test_prune_rejects_unsafe_or_non_normalized_manifest_prefixes(self) -> None:
        prefix = self.temp / "ephemeral"
        self.add_ephemeral_candidate("fixture-ephemeral")
        self.audit("--ephemeral-prefix", str(prefix))
        unsafe_prefixes = {
            "root": "/",
            "home": str(pathlib.Path.home()),
            "cache": str(self.cache),
            "relative": "relative/path",
            "non-normalized": str(prefix / ".." / "other"),
            "unexpanded-home": "~/ephemeral",
        }
        for name, unsafe_prefix in unsafe_prefixes.items():
            with self.subTest(name=name):
                payload = json.loads(self.manifest.read_text())
                payload["ephemeral_prefixes"] = [unsafe_prefix]
                self.rewrite_manifest(payload)
                result = self.apply(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ephemeral prefix", result.stderr)
                self.assertFalse(self.deleted.exists())

    def test_allow_blocked_manifest_is_rejected_outside_cache_prune(self) -> None:
        commands = (
            "init",
            "index",
            "canonical",
            "start-ui",
            "stop-ui",
            "status",
            "schema",
            "cache-audit",
            "keepalive",
        )
        for command_name in commands:
            with self.subTest(command=command_name):
                result = self.run_script(
                    command_name,
                    "--allow-blocked-manifest",
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "--allow-blocked-manifest is valid only with cache-prune",
                    result.stderr,
                )

    def test_protect_candidate_is_rejected_outside_cache_prune(self) -> None:
        commands = (
            "init",
            "index",
            "canonical",
            "start-ui",
            "stop-ui",
            "status",
            "schema",
            "cache-audit",
            "keepalive",
        )
        for command_name in commands:
            with self.subTest(command=command_name):
                result = self.run_script(
                    command_name,
                    "--protect-candidate",
                    self.worktree_name,
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "--protect-candidate is valid only with cache-prune",
                    result.stderr,
                )

    def test_lsof_timeout_is_rejected_outside_cache_prune(self) -> None:
        commands = (
            "init",
            "index",
            "canonical",
            "start-ui",
            "stop-ui",
            "status",
            "schema",
            "cache-audit",
            "keepalive",
        )
        for command_name in commands:
            with self.subTest(command=command_name):
                result = self.run_script(
                    command_name,
                    "--lsof-timeout-seconds",
                    "45",
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "--lsof-timeout-seconds is valid only with cache-prune",
                    result.stderr,
                )

    def test_shell_forwards_repeated_protected_candidates_exactly(self) -> None:
        argv_bin = self.temp / "argv-bin"
        argv_bin.mkdir()
        argv_file = self.temp / "python-argv"
        fake_python = argv_bin / "python3"
        fake_python.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$@" > "$FAKE_PYTHON_ARGV"\n'
        )
        fake_python.chmod(0o755)
        environment = {
            **self.environment,
            "PATH": f"{argv_bin}:{self.bin}:{os.environ['PATH']}",
            "FAKE_PYTHON_ARGV": str(argv_file),
        }
        result = self.run_script(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--apply",
            "--allow-blocked-manifest",
            "--lsof-timeout-seconds",
            "45",
            "--protect-candidate",
            "fixture-first",
            "--protect-candidate",
            "fixture-second",
            env=environment,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            argv_file.read_text().splitlines(),
            [
                str(
                    ROOT
                    / "skills"
                    / "codebase-memory-mcp"
                    / "scripts"
                    / "codebase_memory_cache.py"
                ),
                "prune",
                "--manifest",
                str(self.manifest),
                "--cache-dir",
                str(self.cache),
                "--apply",
                "--allow-blocked-manifest",
                "--lsof-timeout-seconds",
                "45",
                "--protect-candidate",
                "fixture-first",
                "--protect-candidate",
                "fixture-second",
            ],
        )

    def test_unmapped_live_root_blocks_the_host(self) -> None:
        invalid_root = self.temp / "invalid-live-root"
        invalid_root.mkdir()
        name = "fixture-invalid"
        size = sqlite_file(self.cache / f"{name}.db")
        self.projects.append(
            {
                "name": name,
                "root_path": str(invalid_root),
                "size_bytes": size,
                "nodes": 1,
                "edges": 1,
            }
        )
        self.write_projects(self.projects)
        self.audit()
        result = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("host cache manifest is blocked", result.stderr)

        dry_run = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--allow-blocked-manifest",
        )
        dry_payload = json.loads(dry_run.stdout)
        self.assertFalse(dry_payload["applied"])
        self.assertEqual(dry_payload["preflighted"], 1)
        self.assertFalse(self.deleted.exists())

        applied = self.apply(allow_blocked=True)
        applied_payload = json.loads(applied.stdout)
        self.assertEqual(
            [item["name"] for item in applied_payload["deleted"]],
            [self.worktree_name],
        )
        remaining = {
            item["name"] for item in json.loads(self.state.read_text())
        }
        self.assertEqual(remaining, {self.main_name, name})
        self.assertTrue((self.cache / f"{name}.db").exists())

    def test_protected_candidate_does_not_bypass_manifest_blockers(self) -> None:
        invalid_root = self.temp / "invalid-live-root"
        invalid_root.mkdir()
        name = "fixture-invalid"
        self.projects.append(
            {
                "name": name,
                "root_path": str(invalid_root),
                "size_bytes": sqlite_file(self.cache / f"{name}.db"),
                "nodes": 1,
                "edges": 1,
            }
        )
        self.write_projects(self.projects)
        self.audit()

        blocked = self.apply(
            check=False,
            protect=(self.worktree_name,),
        )
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("host cache manifest is blocked", blocked.stderr)
        self.assertFalse(self.deleted.exists())

        allowed = self.run_helper(
            "cache-prune",
            "--manifest",
            str(self.manifest),
            "--cache-dir",
            str(self.cache),
            "--allow-blocked-manifest",
            "--protect-candidate",
            self.worktree_name,
        )
        payload = json.loads(allowed.stdout)
        self.assertEqual(payload["eligible_candidates"], 0)
        self.assertEqual(
            [item["name"] for item in payload["runtime_protected"]],
            [self.worktree_name],
        )

    def test_malformed_manifest_relationships_are_rejected(self) -> None:
        mutations = {
            "blockers": lambda payload: payload["blockers"].append(
                payload["protected"][0]
            ),
            "overlap": lambda payload: payload["candidates"].append(
                payload["protected"][0]
            ),
            "partition": lambda payload: payload["protected"].pop(0),
            "duplicates": lambda payload: payload["candidates"].append(
                payload["candidates"][0]
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.audit()
                payload = json.loads(self.manifest.read_text())
                mutate(payload)
                self.rewrite_manifest(payload)
                result = self.apply(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("manifest", result.stderr)
                self.assertFalse(self.deleted.exists())

    def test_manifest_digest_is_stable_for_payload(self) -> None:
        self.audit()
        payload = json.loads(self.manifest.read_text())
        digest = payload.pop("manifest_digest")
        expected = hashlib.sha256(CBM.canonical_json(payload)).hexdigest()
        self.assertEqual(digest, expected)


if __name__ == "__main__":
    unittest.main()
