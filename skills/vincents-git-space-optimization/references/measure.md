# Measure storage and agent cycle time

## Inventory without changing Git storage

Run the following from the scoped checkout, using a Git version with these
options. Keep raw paths, object names, and private ref lists in the authorized
environment. The equivalent commands in a repository-native inventory are
fine when their coverage is known.

```bash
common=$(git rev-parse --path-format=absolute --git-common-dir) || exit
git rev-parse --absolute-git-dir --is-shallow-repository
git worktree list --porcelain
git count-objects -vH
du -sk "$common"
df -k "$common"
```

Review promisor configuration and the presence of alternates as part of owner
qualification. Resolve registered linked worktrees through their common
directory and storage mounts. A linked checkout's `.git` file is a pointer.
Even when source and object data have different locations, Git administration
remains part of the common store. Consider each registered worktree's index,
HEAD, status, and recovery ownership individually.

| Surface | Record |
| --- | --- |
| Object store | Loose object bytes, pack bytes and count, indexes, cruft/promisor/keep sidecars, temporary files, and alternate stores. Compare `git count-objects` with common-directory use. |
| Per-worktree admin | Index, HEAD, per-worktree refs, reflogs and registration. Do not add them twice if already counted in the common directory. |
| Checkout | Tracked files and materialized paths, plus untracked or ignored data by owner. Measure dependencies, builds, caches, and agent history as their own categories. |
| Physical space | Filesystem and volume headroom, snapshots and sharing, plus peak additional allocation during an operation. File totals are useful attribution data. Shared blocks can make those totals diverge from exclusive disk use. |

On a partial clone, use `git --no-lazy-fetch` for local presence probes when
supported. Confirm support and stop if the supposedly local command hydrates
blobs. Keep filesystem scans bounded and record skipped roots, unavailable
mounts, and sampling limits. [Git object inventory](https://git-scm.com/docs/git-count-objects) ·
[Common and per-worktree layout](https://git-scm.com/docs/gitrepository-layout) ·
[AgentRinse Git inventory](https://github.com/vincentkoc/agentrinse)

For heap, I/O, or CPU diagnosis during Git commands, use elapsed time and
resource counters from the host. Git Trace2 can break down command lifecycle
and child work. Keep traces private until ref names, paths and arguments have
been reviewed. `git-sizer` is a structural profile for a suitable full clone.
Treat reported object dimensions as explanations of pressure, with separate
filesystem and transport measurements.
[Git Trace2](https://git-scm.com/docs/api-trace2) ·
[git-sizer](https://github.com/github/git-sizer)

## Compare a cold task and a warm iteration

1. Freeze base and head, refs, paths, worktree profile, Git version, provider,
   filesystem, and workload. Record the condition of caches and remote leases.
2. Time revision resolution, initial fetch, checkout materialization,
   dependency setup, the first useful test or build result, and the next edit
   through the same result. Keep queue and host contention with the run.
3. Track transfer and hydrated bytes, index and pack growth, materialized
   files, and peak and final storage. Measure first access to old contents or
   a wider profile when it is a normal part of the task.
4. Interleave matched baseline and candidate runs. Keep the same semantic
   correctness checks, sample count, and cold/warm boundaries. Report median,
   a tail measure when the sample supports it, and representative regressions.
   Small local fixtures establish mechanics. Real same-workload samples
   establish timing and capacity.
5. Record the tradeoff. A copy-on-write pass can reduce repeated storage and
   add validation and inode work. A smaller initial clone can need more
   hydration later. Track time to first useful result and repeat iteration
   alongside storage. For PR open-to-merge measurement, use the
   [CI article's cohort method](https://vincent.build/openclaw-ci-cost-reduction/#flow-method).

Use a dedicated volume or otherwise stable filesystem conditions before
inferring physical storage from allocation deltas. Record those conditions
and distinguish logical, allocated, and exclusive bytes. Snapshots and other
writers can change free space independently.

## Shareable results template

```text
Repository, task, Git version, filesystem, and comparison revisions:
Common store, index, checkout, dependency, and build bytes:
Fetched and hydrated bytes, peak allocation, and final allocation:
Cold time to first useful result and warm edit-to-result time:
Retained history, paths, checks and fallback:
Samples, counterexamples, risks, and source links:
```
