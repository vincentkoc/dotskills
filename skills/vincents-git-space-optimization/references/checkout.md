# Choose the smallest checkout that can do the work

History depth, fetched object types, and materialized paths are independent
choices. Start from the commands a consumer actually runs, including
release/tag validation, renames, builds, workspace discovery and fallback.

| Workload | Candidate | What to prove |
| --- | --- | --- |
| Long-lived offline development or shared worktree owner | Complete, healthy store with linked worktrees | Exact refs and objects, supported allocator, independent indexes, no borrowed storage dependency. |
| Disposable tip-only check | Shallow checkout of the target ref | No merge-base, history, tags, or cross-ref assumption. Confirm the exact resolved SHA. |
| Ancestry, tags, path decisions or old revisions online | Blobless clone or fetch, with the required commit graph and refs | Prove merge base, tag peeling and offline presence where needed. Measure later blob reads and authentication. |
| Small portion of a repository | Sparse checkout, often with blobless fetch and a sparse index | Validate every required path, root manifest, generator, symlink, and submodule. Check tool compatibility with sparse index. |
| Metadata-only job or source export | No checkout, exact-ref archive, or purpose-built source capsule where compatible | Verify ancestry if needed, source bytes, modes, symlinks, LFS and submodule behavior, and provenance. |
| Repeated remote proof | Incremental sync on a compatible existing lease or reusable verified capsule | Check changed, deleted and generated paths, trusted input identity, and isolated fallback. |

[Git clone](https://git-scm.com/docs/git-clone) ·
[Partial clone design](https://git-scm.com/docs/partial-clone) ·
[GitHub's shallow and partial clone guide](https://github.blog/open-source/git/get-up-to-speed-with-partial-clone-and-shallow-clone/) ·
[Sparse checkout](https://git-scm.com/docs/git-sparse-checkout) ·
[Git archive](https://git-scm.com/docs/git-archive)

## Keep CI ancestry and trust intact

- Pin candidate and trusted workflow revisions independently. Reuse a checked
  out index as a source for trusted files only when their source revisions
  match and the export preserves the needed bytes and modes. Use the separate
  trusted checkout when revisions differ.
- Fetch required refs and history early. For release validation, verify the
  exact tag object, signature if required, and peeled commit. An unavailable
  object, incomplete ancestry or Git error calls for the owned fallback.
  Record a negative ancestry result only on a complete comparison graph.
  Exercise a mismatched trusted and candidate revision and the full fallback.
  For path-only scope with known exact
  revisions, `git diff --name-status --no-renames -z "$base" "$head"` makes
  old and new paths explicit and avoids rename similarity reads. Retain rename
  detection when callers depend on it. Use the merge base explicitly when the
  contract is a PR diff rather than a comparison of two arbitrary revisions.
- Validate absence using a local-only presence probe. Test normal reads
  separately. Blob filters defer contents to a promisor remote, and can fail
  when credentials have been removed, the server lacks filter support, or a
  workload is offline. Budget transfer and latency for normal follow-up
  reads. A tree filter can defer directory history too. Reserve it for a
  disposable workload that does not walk historical paths.
- Verify behavior of the pinned checkout action. GitHub's checkout action
  currently uses an explicit fetch filter when supplied and defaults sparse
  fetches to blobless when the filter is omitted. Sparse path rules determine
  materialization. Try the required tags, paths, and full fallback on the
  production entry point. Keep runtime and proof coverage when moving the
  metadata-only stage to a smaller checkout. In an inline-only job, prefer
  no checkout. If the action must initialize Git without files, test a
  non-cone exclusion on the exact runner, such as `!/*`. Cone-mode rules
  include top-level files, so a cone with no selected dirs has different
  behavior.
  [Actions checkout source](https://github.com/actions/checkout/blob/main/src/git-source-provider.ts) ·
  [Frozen planner regression](https://github.com/openclaw/openclaw/pull/216182)

## Pay for shared history once

Linked worktrees share Git objects but still have separate indexes and
working files. Use the repo's allocator so checkout ownership, registration,
and closeout stay coherent. Keep full or online owner requirements where the
allocator needs them. Prefer one independently recoverable owner per
repository and trust domain. Git alternates and clone `--shared` introduce a
dependency on another store's object retention. `--reference` with
`--dissociate` can use a local seed and then copy the borrowed objects for an
independent clone. Measure the resulting duplication and peak bytes.

A sparse index can shrink index work for sparse paths. A supported file
system monitor can reduce repeated status scans in a populated checkout.
Benchmark them separately from storage changes. Watch tool compatibility,
daemon cost and cold startup.
[Sparse-index measurements](https://github.blog/open-source/git/make-your-monorepo-feel-small-with-gits-sparse-index/) ·
[Filesystem monitor](https://git-scm.com/docs/git-fsmonitor--daemon)

Where supported, copy-on-write can share unchanged **tracked file data**
between independently writable trees. Check donor and target filesystem,
blob and file mode correctness, and independent edits. Keep symlinks,
checkout filters, line endings and hooks under native checkout ownership.
Exercise fallback on an unsupported or modified donor. Ordinary hardlinks
between editable worktree files can couple edits. Keep dependency installs
separate unless lockfile, runtime, platform, workspace links, and producer
ownership match. Reuse package stores and caches under their native contract.

[Git worktrees](https://git-scm.com/docs/git-worktree) ·
[Linked worktree lifecycle](https://github.com/vincentkoc/dotskills/tree/main/skills/operations-worktree) ·
[PR workspace history policy](https://github.com/openclaw/openclaw/pull/195210) ·
[Crabbox warm source reuse](https://github.com/openclaw/openclaw/pull/213983)
