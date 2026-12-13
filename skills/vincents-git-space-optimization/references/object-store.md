# Prevent history growth and maintain existing stores

## Prevent recurring bytes

Look for large or frequently regenerated blobs, repeated source copies,
loose objects, and long-lived duplicate stores. Use scoped history and
object-size analysis to attribute new growth. Stabilize the inputs before
tuning packing. Keep generated output deterministic and avoid rewriting
unchanged files. Use a stable order and common metadata headers where they
preserve semantics. Leave delta-friendly text uncompressed in Git when
appropriate. Recompressing an entire generated blob can make a small
logical edit change many stored bytes.

Use release assets, a package registry, or Git LFS for suitable large
binary payloads with an explicit consumer contract. Check offline use,
reproducible downloads, authentication, network cost, and artifact retention.
Moving new versions out of Git leaves historical objects reachable until
their refs and retention policy change. LFS migration of existing versions
may rewrite history.
[GitHub large-file guidance](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github) ·
[Repository limits](https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits)

## Reproduce a delta comparison

Prepare a nonempty, deduplicated list of full object IDs from the same
pinned path history or reachability scope. Verify every object is present
in the independent, disposable full clone. A reduced object list supports
comparisons within that population. It does not account for cold objects,
other refs, or recovery data. Use bounded CPU and memory. In an isolated
Bash test, stream the same object set twice and compare output bytes, CPU
and wall time. Keep Git version and packing options constant.

```bash
set -o pipefail
test -s "$oids" || exit 1
git --no-lazy-fetch pack-objects --stdout --threads=1 --window-memory=64m <"$oids" | wc -c || exit
git --no-lazy-fetch pack-objects --stdout --threads=1 --window-memory=64m --no-reuse-delta <"$oids" | wc -c || exit
```

The pipeline emits one candidate pack to a counter. Existing packs stay
in place. Pick representative histories, including expensive new versions.
Compare packs, indexes and reachability in a disposable full-store rehearsal
before estimating whole-store savings. Build it from a consistent source
snapshot on independent storage with measured headroom. If that is unavailable,
leave whole-store savings unquantified. `--no-reuse-delta` recomputes deltas
while `--no-reuse-object` also forfeits reuse of compressed object data.
[Git pack-objects](https://git-scm.com/docs/git-pack-objects) ·
[Git repack](https://git-scm.com/docs/git-repack)

## Choose the intervention for the measured bottleneck

| Symptom | Candidate and boundary |
| --- | --- |
| Slow history or ancestry queries | Evaluate a commit-graph. Changed-path Bloom filters can help compatible path-history queries. Measure results and write cost. Graphs primarily help query time. |
| Many packs and slow object lookup | Evaluate a multi-pack index and version-appropriate bounded repacking on a disposable owner. Measure reads, writes, peak allocation, and steady-state size. An index can improve lookup while leaving pack bytes in place. |
| Loose-object growth | Review bounded loose-object packing and task scheduling. Distinguish object creation from expiry and pruning. |
| Excessive delta cost or demonstrably suboptimal existing deltas | Compare pack reuse with recomputation at the same object population. Choose thread and memory budgets and preserve an independent rollback copy. |
| Orphan-looking temporary pack, lock or registration | Identify the producer, exact holder, lifecycle record, and file identity. Use the native owner for approved recovery. Unknown state or an active writer retains the data. |
| Widespread duplicate history | Compare independently recoverable owners and linked checkouts. Migrate users through the owning allocator. An alternate dependency can keep donor storage protected. |

[Commit graphs](https://git-scm.com/docs/git-commit-graph) ·
[File history and Bloom filters](https://github.blog/open-source/git/gits-database-internals-iii-file-history-queries/) ·
[Multi-pack index](https://git-scm.com/docs/git-multi-pack-index) ·
[Git maintenance](https://git-scm.com/docs/git-maintenance) ·
[Scalar](https://git-scm.com/docs/scalar)

## Protect the live owner

For an explicitly authorized shared-store change, identify every linked
worktree, alternate consumer, process, host or mount that can write it.
Use an owned maintenance window, an independently verified recovery copy,
and headroom for old and new packs at once. Keep enough space for indexes,
cruft, writes, and the recovery path. A live or unknown writer, low headroom,
or a missing recovery copy is a blocker. Published defaults and automatic
maintenance are versioned. Inspect task selections, scheduled registrations,
prefetch and expiration before applying any profile.

An authorized full repack with delta recomputation can keep commit IDs
unchanged. Pack deletion, pruning and reflog expiry have different effects.
Review options against installed Git. A cruft pack groups unreachable
objects, and an expiry setting changes which objects survive. Future
maintenance can still delete them. Review the behavior of the proposed command
on an isolated copy, including kept packs and loose unreachable objects.
Leave immediate pruning out of live-store procedures.
Keep a pre/post inventory of refs, recovery roots, object IDs and worktree
indexes. Check the object store with `git fsck --full` and verify any
multi-pack index, then reopen representative worktrees and measure actual
reclaimed bytes and query latency.

Never infer safety from a stale timestamp, absent pane, or free-space
pressure. A history rewrite changes published IDs and recovery assumptions.
Treat it as a separate approved migration with protected refs, consumer
coordination and rollback. Use intact native repositories for ordinary
authoring and maintenance evidence.
[Garbage collection and concurrency](https://git-scm.com/docs/git-gc) ·
[History rewrite risks](https://git-scm.com/docs/git-filter-branch)
