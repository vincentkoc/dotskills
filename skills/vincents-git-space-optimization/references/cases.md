# Cases and rollout patterns

## A staged checkout is a set of contracts

OpenClaw's full-release nightly job needed complete commit history and the
target tree. Its checkout change retained both while adding a blob filter.
An earlier run took 1,112 seconds just to fetch. The PR had a concrete
baseline and kept coverage, with the eventual hosted runtime saving still
to be measured. Linux release work used a related filter while retaining
its validation requirements. A later sparse-planner repair shows why an
apparently unrelated file can be part of the planner's input contract.

For jobs that resolve refs and check ancestry or ownership, consider fetching
commit metadata with a blob filter and materializing only the trusted helper
files. Plan separately for proof jobs that need builders, tests, or linked
worktrees. Test the exact tag, branch and SHA paths, plus fallback. If a
provisioner already has the identical trusted revision, compare a verified
index export with a second source fetch.

[Nightly watcher checkout](https://github.com/openclaw/openclaw/pull/210231) ·
[Linux release fetch](https://github.com/openclaw/openclaw/pull/199993) ·
[Sparse planner repair](https://github.com/openclaw/openclaw/pull/216182)

## Resolve a remote ref before fetching source

Crabpot's canary resolver checked out OpenClaw to read the commit ID for
`main`. The resolver now uses `git ls-remote --exit-code --refs` against
the trusted upstream and full `refs/heads/main` ref. It accepts one
well-formed result for that ref, retries selected Git failures within
a fixed budget, and passes the validated commit ID to the test matrix.
The matrix checks out that exact commit and compares its local HEAD
with the resolver output before testing.
[Crabpot change](https://github.com/openclaw/crabpot/pull/1207) ·
[Git reference lookup](https://git-scm.com/docs/git-ls-remote)

The old resolver's checkout took 112 seconds in a hosted pull-request
run. The first run on merged `main` resolved the ref in 2 seconds, and
all three platform jobs passed their exact-revision check. These timings
cover the resolver step. Use this pattern for jobs whose output is a
commit ID. Jobs that inspect ancestry or file contents need the
corresponding Git objects.
[Baseline resolver](https://github.com/openclaw/crabpot/actions/runs/49167020145/job/151248809253) ·
[Merged resolver](https://github.com/openclaw/crabpot/actions/runs/49253805398/job/151530261257) ·
[Platform checks](https://github.com/openclaw/crabpot/actions/runs/49253805398)

## Match each scanner's checkout to its inputs

ClawGrit Reports scoped its Actions checkout to workflow files, local helper
scripts, and action manifests at any depth. Its JavaScript/TypeScript job
kept the tree by default and skipped two benchmark payload names at
paths owned by the report producer. The pinned extractor selects specific JSON
configuration names. The sources here read the dispatch workflow and GitHub event
data. For JavaScript/TypeScript, Git's matcher confirmed that the rules omitted
1,014 files totaling 9.39 GB of logical checkout input. The rules also kept
source inside directories with those same names.
[Actions change](https://github.com/openclaw/clawgrit-reports/pull/78) ·
[JavaScript/TypeScript change](https://github.com/openclaw/clawgrit-reports/pull/79) ·
[Pinned extractor](https://github.com/github/codeql/blob/codeql-cli/v2.27.6/javascript/extractor/src/com/semmle/js/extractor/AutoBuild.java#L381)

| CodeQL job | Scheduled checkout before | First scheduled checkout after |
| --- | ---: | ---: |
| Actions | 98 s | 2 s |
| JavaScript/TypeScript | 93 s | 8 s |

Both scheduled runs used CodeQL 2.27.6. Each job extracted the same paths,
ran the same queries, and uploaded the same analysis category and rule
count. When testing a sparse checkout for a scanner, compare completed
extraction paths and query IDs along with checkout time. Report logical
input bytes separately from network transfer and physical disk usage.
[Scheduled baseline](https://github.com/openclaw/clawgrit-reports/actions/runs/49067453200) ·
[Scheduled result](https://github.com/openclaw/clawgrit-reports/actions/runs/49213936801)

## Make a one-line edit cheap to prove

A warm Crabbox lease still waited while local setup copied and hashed the
whole source tree. The later change reused a verified per-worktree mirror
so a small edit could transfer only changed input. It also fixed a mirror
invariant exposed by the actual downstream Git operation. Replay two
successive runs. A one-shot cold success cannot prove incremental reuse.
Keep independent fallback and reject stale or incompatible input.
[Crabbox source-capsule reuse](https://github.com/openclaw/openclaw/pull/213983)

Treat every checked-out file as preparation work. Compare fewer paths,
parallel materialization where supported, and filesystem sharing separately.
The fastest first checkout may differ from the lightest storage footprint
or the fastest next edit. Count worktree materialization, dependencies and
proof separately, including failures and repeat work. In one local OpenClaw
preflight example, two checkout workers reduced median materialization
from 78.0 to 60.5 seconds over five pairs, with two slower candidate runs.
The test used fresh trees backed by shared local objects. Qualify the
actual CI lane separately.
[OpenClaw preflight benchmark](https://github.com/openclaw/openclaw/commit/26793491157cd8e675da7d1f9410083a116bb100)

## Bound repeated work on shared storage

If content history commands trigger many small promisor fetches, measure
command-level fetch counts and pack growth. One OpenClaw change extended
its existing history owner to batch deduplicated missing blobs for known
queries, while retaining the original command and path scope. This can pay
off when old contents are frequently needed. Start with a measured hot
query and use bounded hydration or a full local store as workload warrants.
[Shared history batching](https://github.com/openclaw/openclaw/pull/197448)

Treat abandoned scratch and temporary packs as their own inventory.
Keep producer and active-holder evidence with each candidate, and use the
owning cleanup route only for positively identified, authorized artifacts.
[OpenClaw scratch and repack cleanup](https://github.com/openclaw/openclaw/pull/202122)

## Keep generated history delta-friendly

A translation-memory format can repeat locale pairs, path identities and
hashes on every row. Store shared fields once, choose a stable row order,
preserve aliases and matching behavior, and avoid regenerating timestamps
for unchanged content. Use dual readers through a real regeneration when a
format change needs compatibility. Verify the complete generated corpus
reads as the same dictionaries. Compare output bytes and a pack of the
same history population separately. A smaller new representation controls
new growth, and existing history needs its own measurement and proposal.

A path-only publish or refresh check can often keep full ancestry with
blobless history. A source diff that reads an old catalog, verifies content
or detects renames has additional hydration needs.

## Local fixture readout

One disposable Git 2.56.0 fixture used six commits. Each commit changed a
small selected path and a deterministic 512 KiB payload outside that path.
A local file-protocol origin had filtering enabled. The table reflects
`git count-objects -v` pack KiB after materialization in one run. It describes
object presence and hydration, with no WAN or production speed claim.

| Checkout | Initial pack KiB | After reading an old payload | First commit available for ancestry |
| --- | ---: | ---: | --- |
| Full | 3,076 | 3,076 | Yes |
| Shallow, depth one | 513 | Unavailable at that depth | No |
| Blobless, complete current tree | 516 | 1,030 | Yes |
| Blobless, sparse current tree | 4 | 517 | Yes |

The full-history variants reported identical changed paths with rename
detection disabled and fetched no new pack bytes for that path-only check.
Both blobless variants hydrated the old blob on an explicit content read.
A linked worktree used the same common directory as its owner and a separate
administrative directory.

Reproduce with a disposable origin and equal heads, using a transport
that honors the filter. An ordinary local-path clone can use local-object
optimizations, so use `file://` for this fixture. Inspect object presence
before `git show` and count again after. Use more samples and a realistic
working tree to measure performance.
[GitHub's clone measurements](https://github.blog/open-source/git/git-clone-a-data-driven-study-on-cloning-behaviors/) ·
[Measurement method](measure.md)
