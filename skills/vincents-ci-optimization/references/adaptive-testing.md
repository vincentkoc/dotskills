# Adaptive testing

## Build a deterministic plan

Start from exact base and head revisions. Keep old paths for deletions and
both paths for renames. Use base-side ownership when a path changed or went
away. Inventory runnable entries by test file, configuration, runtime,
platform, and setup. Layer
explicit rules, adjacent tests and reverse dependencies, including aliases and
workspace edges. Add policy watches, changed tests, protected owners and fixed
smoke coverage before constructing jobs.

Give each selected entry a reason. Keep dependencies invisible to ordinary
imports explicit. Examples include runtime file reads, fixtures, generated
inputs, dynamic imports, mocks, schemas, lockfiles and build settings. Require
the planner to find executable owners and valid shard metadata for selected
tests. Widen to a known comprehensive lane when the base, evidence, inventory
or owner is missing or ambiguous. An empty plan is valid only for a proven
no-work case and must still produce the expected required status.

Use language and platform boundaries where the proof is independent. A
TypeScript-only change can avoid an independent Rust job when the whole input
map supports that decision. Rust config, shared fixtures, unclear deletions
or incomplete classification keep the relevant broader lanes eligible.

## Prove selection and rollback

1. Replay representative historical changes, including pre-fix revisions with
   known failures. Run the selected regression and verify that it fails for
   the expected reason. Cover changed tests, renames, deletions, shared
   configuration, fixture reads, and missing inventory. Test fallback through
   the workflow that publishes the required status.
2. Freeze a proposed plan before running the full lane in shadow mode. Join
   proposed and observed outcomes by test, configuration and runtime. Report
   missed failures and work avoided, with counts, denominators and missing
   data. Track flaky outcomes and samples with no failures separately. A
   previous green run alone cannot qualify an omission.
3. Scope any unchanged-input reuse to reviewed entries. Bind it to the inputs
   actually read, execution environment and policy version. Invalid, expired
   or incomplete records run the test. Explicit ownership still takes
   precedence. Test direct fixture reads by changing the fixture and observing
   selection and the expected failure.
4. Roll out with a full-run switch. Keep scheduled and release coverage under
   their own policies. Sample full runs, route misses to the owner, and widen
   or revert when a missed regression invalidates the plan.

If you evaluate learned ranking, compare it with the deterministic baseline on
held-out changes and code owners. Record predictions before outcomes arrive.
Keep learned omission experimental until it meets the repo's coverage and
rollback criteria. In the article's snapshot, the live PR selector was
deterministic and learned scores were shadow evidence.

## Keep the observation usable

Record the inventory before execution and append outcomes as tests finish.
Interrupted, unobserved and unsupported entries stay unknown. Keep valid
outcomes when a graph export exceeds its size limit, and leave that graph
unavailable. Qualify complete records at the test/configuration/runtime boundary
even when another job fails. Keep provenance with each proposal and observation
so evidence from different revisions, toolchains or lock inputs cannot join by
filename alone.

Set an acceptable miss budget before considering learned omission. Evaluate
the model against a graph-only baseline on held-out owners and historical
failure episodes. Count repeat revisions of one incident once. A small or
failure-free sample says little about the true miss rate. Reject candidate
tools that silently drop unanswered entries, accept stale evidence or lack
support for a required runtime.

## OpenClaw implementation

- [Pinned workflow and retained checks](https://github.com/openclaw/openclaw/blob/a7d05c7af04aa17ac57c994da238d0c60f058ca6/.github/workflows/ci.yml)
- [Pinned test ownership and import selection](https://github.com/openclaw/openclaw/blob/a7d05c7af04aa17ac57c994da238d0c60f058ca6/scripts/test-projects.test-support.mts)
- [Pinned changed-test CI planner](https://github.com/openclaw/openclaw/blob/a7d05c7af04aa17ac57c994da238d0c60f058ca6/scripts/lib/ci-changed-node-test-plan.mts)
- [OpenClaw adaptive CI experiments](https://github.com/openclaw/openclaw/blob/ed770a5d518908df030196c3aaab7dbdff3c3fae/docs/ci/adaptive-testing.md)
- [Vincent Builds technical appendix and worked examples](https://vincent.build/openclaw-ci-cost-reduction/)
