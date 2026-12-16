---
name: operations-worktree
description: Create managed Git worktrees from a verified healthy owner, verify dependency reuse, and report explicit checkout and recovery outcomes.
license: MIT
metadata:
  source: "https://github.com/vincentkoc/dotskills"
---

# Operations Worktree

## Purpose
Create and manage worktrees safely and consistently across projects while avoiding stale branch bases.

## When to use
- You need a new task branch in a new worktree.
- You are juggling many concurrent worktrees.
- You need to avoid branching from stale local `main` or local `HEAD`.

## Workflow
1. Identify the producer: shell GWT, a repository-native wrapper, or an application
   that owns sessions or sandbox projections. Resolve the repository identity,
   canonical owning checkout, Git common directory, and existing worktree registrations.
   A `.git` entry does not make an application-owned workspace a personal GWT task;
   preserve its native allocation, relocation and retention lifecycle.
   Preserve dirty owner state.
   Read the repository's worktree and dependency rules.
2. Inspect existing worktrees before creating another checkout.
   Reuse an existing task-owned worktree only when its identity, branch, and ownership match.
   Do not adopt another session's checkout.
3. Use a healthy owning checkout accepted by the installed wrapper.
   An unsafe, shallow, or promisor source is not permission to create an ad hoc clone.
   Do not bypass worktree creation with raw Git, copied repositories, or temporary clones.
   A refusal stops creation, not diagnosis. Repair that same verified owner within existing task authorization, then let the wrapper recheck it.
   Report the concrete blocker if no qualified owner is available.
4. Use `gwt help` for discovery and `gwt root` to resolve the configured managed root.
   Keep new worktrees under that root or a repository-native managed root.
   Do not place new checkouts in arbitrary sibling or temporary directories.
   For server placement policy, use the existing account-specific
   `DOTFILES_WORKTREES_ROOT` setting; preserve unrelated workstation defaults.
   Check the host policy, actual account homes, physical path, mount and permissions
   separately: `gwt root` reports a value, not an access boundary.
   Changing this setting neither relocates existing work nor controls application
   allocators. Use the native owner to update registrations and persisted references;
   do not substitute shell GWT for an application's workspace lifecycle.
5. Verify the download policy before any fetch.
   Task-required additive fetch or unshallow is not GC, repacking, pruning, or owner consolidation.
   Recheck current state; do not repeat completed repair or ask again for an already authorized step.
   Respect contention, suppress automatic maintenance/pruning, and preserve local branches, HEAD/index, patches, and registrations.
   Distinguish a verified current remote base from a cached local ref.
   Cached refs do not prove the latest head.
   When freshness cannot be verified, report that gap rather than silently substituting a stale base.
6. Before creation, choose the repository-prescribed, documented closeout route supported on this host.
   - Use `gwt new <branch> <start-point> --finish-managed` when required, requested, or supported by a qualified closeout route.
     An advertised flag alone does not qualify that route.
     The start-point is optional. Keep the runtime `CODEX_THREAD_ID`.
     Outside Codex, set a stable task-specific `GWT_OWNER_ID` before creation.
   - Where repository policy permits, use ordinary `gwt new <branch> <start-point>` from the verified owner and configured root.
     Preserve its normal ownership, recovery, and non-force removal guards.
   - Repository-native wrappers use their documented creation and closeout commands.
   Finish enrollment is optional and creation-only. It records ownership and does
   not authorize removal. It is not a prerequisite for development, maintainer work,
   or ordinary authorized cleanup; keep repository-native lifecycles independent.
   Never unenroll, recreate, relocate, or adopt an existing managed tree to bypass its record.
   Stop creation if the wrapper is unavailable or still refuses the repaired owner.
   Do not substitute an unrestricted raw-Git creation route.
7. Verify the returned path, managed root, registration, owner, branch, and HEAD.
   For personal finish, verify that the successful creation result names this
   worktree and owner with `retirement_state` set to `enrolled`. If incomplete,
   confirm with `gwt finish-status --worktree <path> --read-only` before work.
   On partial failure, inspect the checkout, registration and lock before retrying.
8. Verify dependency reuse under [Dependency Ownership](#dependency-ownership).
9. Use scratch when helpful without waiting for approval or announcing each file.
   Reuse one private ignored directory inside the task worktree when available.
   Read `references/task-artifacts.md` before work that retains evidence,
   publishes expensive artifacts, or needs a resumable phase/blocker receipt.
10. For OpenClaw, use its current `AGENTS.md` and native review/release lifecycle
    helpers. Do not override their exact-head or evidence rules here.
11. Finish with the explicit [Closeout](#closeout) result.

## Dependency Ownership

Inspect the source pin and actual installed package-manager metadata separately.
Verify lockfile compatibility, workspace dependency graph, patches, platform, linker layout, and resolved dependency paths before reuse.
A matching store path or package-manager major version does not prove compatibility.
Do not assume a root dependency symlink supplies every workspace package.

APFS copy-on-write package imports can share storage without sharing a Git checkout.
They are not Git snapshots, worktree creation, or cleanup.
Do not infer physical reclaim from logical dependency sizes.
Inspect the installed package manager's contract before applying an APFS optimization.

Follow the repository and user dependency rules, existing authorization, and shared-symlink guards.
If the install is incompatible or missing, use the repository's approved proof route.
Do not add a new approval requirement for dependency work already authorized by that route.

## Closeout

Preserve [Codex and Claude history](references/task-artifacts.md#agent-history-is-not-task-scratch);
task closeout never makes it disposable.

After the last consumer exits, remove your scratch before signoff even when
the checkout stays. Use `rmdir` for empty parents you created. Git can still
report an empty ignored directory and block the unattended release inventory.
Never declare a shared parent disposable to clear that blocker.

Report the exact task-owned path, branch, HEAD, owner, and remaining work.
Give each task checkout an explicit outcome:

- `retained`: keep the checkout, with its reason and next owner or action.
- `blocked`: name the missing proof or permission and the exact unblock action.
- `removed`: report only after authorized removal verifies path and registration absence.
- `unknown`: preserve an incomplete removal result; reconcile its exact intent read-only before recovery.

Normal owner finalization includes disposing of routine task output and closing
its exclusive checkout when no unfinished work, required evidence or shared consumer needs it,
unless the user asked to keep it. Do not request a new cleanup approval for
that closeout. Use the native owner release/removal route; task completion
does not permit bypassing its guards or touching another owner's workspace.
If native closeout defers removal, record the exact retry command, responsible
owner, and the condition that must clear. Claim automatic retry only when an
installed consumer actually owns it. Report that disposition once; do not keep
the task running merely because a checkout remains.
Optional proof or profiling must not become a new closeout requirement.
After required validation and delivery, or explicit cancellation/supersession,
routine task logs, receipts, test captures, proof archives, build output, and
checkpoints are disposable by default. Include them in authorized task cleanup;
do not require an archive, external publication, retained copy, or another
discard approval. Explicit user discard overrides earlier task-local retention.
Required validation and deliverable contracts remain unchanged.

For a known finite task, one execution owner checks current path/registration,
Git state, owners/holders/locks, and shared dependencies, uses the installed
native closeout route, then verifies the outcome. Use chat for the result;
do not impose fleet delegation, a typed host audit, or a new cleanup manifest.
Use the installed wrapper or an explicitly reviewed coherent source bundle.
Source availability alone does not qualify removal or change the installed tool.
Keep unfinished or unknown source, live owners, credentials, other-owner data,
shared dependencies, and actual release/customer deliverables protected. Known
obsolete amend/rebase/reflog versions of finalized work need no archival refs;
this does not authorize shared-store expiry or pruning.

For superseded, cancelled or already-applied work without a matching PR, use
`gwt cancel --reason <text>` only when the installed helper advertises it.
Cancellation records the disposition; it need not invent PR proof. Continue
through the installed finalized-task closeout route when available. If that
route is unavailable, report the concrete native limitation once rather than
repeating finish or creating another recovery archive.
Ordinary and repository-native checkouts keep their existing authorized lifecycle:
removal requires current ownership and live-use checks, protection of unfinished
work, and the repository's approved non-force procedure.

Personal GWT completion applies only to explicitly enrolled `--finish-managed`
worktrees. Before invoking finish, release or removal, verify current task and
host authorization and that the deployed helper is qualified for that exact
route. Keep report-only lifecycles report-only, without invoking finish, release
or removal. Missing current authorization or qualification for the selected route
retains the checkout without running a lifecycle command. A separately authorized
native manual route has its own qualification and admission gates.
Treat advertised options as capability discovery. Verify authorization and
qualification separately.

After those gates pass, in the same turn you open or update a full PR or mark a
draft ready, verify that the live PR is ready for review or merged and that its
repository, actual target and published head match the task and checkout. A draft
alone does not qualify for removal. Sign off a disposable checkout and complete
native foreground closeout only as its admitted route permits. Use
`gwt finish --pr <full URL>` for a single PR and the appropriate dependency flags
below for multiple PRs. Normal finish/release, worker and missing-checkout routes
still require merged proof before removal. Only an explicitly authorized
foreground published-ready native route can remove a present checkout before
merge; once its native admission passes, it need not wait for CI, review or merge.
For later changes to the same PR, verify its current published head and create a
fresh task checkout from that commit. With GWT, use a new local continuation
branch with a distinct managed path. The retired path stays recorded and cannot
be enrolled again. Preserve the original branch and push the continuation
explicitly to the verified PR head repository and branch.
Current helpers include owner release in plain finish. If the installed helper
still documents completion alone, include its supported `--release` option.
Treat generic Codex Stop as turn-scoped attention only, never completion or release.

Foreground completion uses the native task-closeout owner; it does not require
unattended-worker activation. Use `gwt release` for an already completed owner
when supported. Every enrolled owner must complete and release against the same
proof. `pr-not-merged` retains the checkout until a separately authorized native
manual route admits its exact proof. For a present single-PR checkout, use
`gwt rm <literal-path> --finalized` from the owning checkout
only when separately authorized for the task and host, the deployed helper is
qualified for that manual route, and its native contract admits the exact
published-ready proof. No pins may remain and every owner must have released.
Retain the checkout if native admission refuses.

Keep an owner-scoped `gwt finish-pin --reason <reason>` while unfinished work
or recovery needs the checkout. Only the pin's owner clears it with
`gwt finish-unpin --reason <reason>` when that need ends. Owners must release
afresh afterwards.

For dependencies whose PRs all target the same final branch, use
`--target <final branch>` as needed and repeat `--wait-for <full PR URL>`.
That route requires all declared PRs to merge at their recorded heads
before removal.

For a PR that targets another PR's published branch, apply the task and host
authorization and deployed-helper qualification gates above to the selected route
before invoking either `--stack-parent` or `--finalized`.
Check the selected `gwt help` for both options as capability
discovery only. When the separately authorized, qualified native route admits
the exact published-ready proof, repeat
`--stack-parent <full PR URL>` for each immediate parent in order through the
actual final branch. The [native GWT closeout instructions](https://github.com/vincentkoc/dotfiles/blob/master/functions/gwt/README.md#completion-and-unattended-removal)
give the full command. Native admission verifies the exact PR graph and
published branch tips. Use the explicit foreground published-ready route from
the owning checkout for a present checkout only with no pins and all owners
released. Normal finish/release, worker and missing-checkout closeout still
require merged proof before removal.
If the selected helper lacks the required options or admission refuses,
report the exact blocker. Preserve the PR graph and any actual checkout
consumers. Do not retarget, omit a dependency, or bypass a native refusal to
remove a checkout.

Resume before further use. `gwt resume`, `gwt cd`, reuse through `gwt new`,
and sparse-profile changes invalidate prior completion and releases.
Head, target or dependency changes require fresh completion and release;
adding a pin reactivates ownership and any pin change invalidates releases.
Never sign off for another owner.

`gwt finish-status` reads recorded state; `gwt finish-check` refreshes proof
without removal. On an explicitly activated, natively qualified host, the same
`gwt finish-check --all --apply --policy <absolute path>` consumer can revisit
pending merges and departure. Installing source or reporting release capability
does not activate deletion or prove removal readiness.
The wrapper parks only its own shell; checkout/admin CWD, FD or mapped holders
still block removal. Preserve native guard failures and their exact reasons.
After the recorded condition clears, use the scoped native retry command from
the owning checkout. Describe a retry as scheduled only when an installed
consumer owns it.

If a checkout expected to be finish-managed reports `not-enrolled`, retain it and diagnose the discrepancy.
The creation-lock exception below applies only after that diagnosis.
Do not call managed finish on ordinary or repository-native checkouts or retrofit enrollment.
Missing enrollment alone does not block their ordinary authorized closeout.
Verify the exact path and registration, task ownership, clean Git state, no live
users or locks, and that source and required recovery content remain available
before native non-force removal. Retain only for a concrete unresolved condition,
not missing enrollment alone; existing cleanup authorization still applies.
Do not retrofit enrollment or recreate a checkout for release capability.
Existing report-only enrollments remain report-only. Respect the installed
native manual closeout contract without bypassing a refusal.
When the qualified wrapper advertises finalized manual removal, use
`gwt rm <literal-path> --finalized` for an explicitly finalized enrolled task.
Unenrolled tasks use ordinary `gwt rm`. Name only
known disposable ignored roots with repeated `--discard-ignored <relative-root>`
when needed. This owner-managed route is separate from automatic host
qualification; never edit its lifecycle state.

For a stranded GWT creation-only lock, prefer the native owner's recovery command.
If none exists, explicit user approval for that exact lock permits one
`git -C <owner> worktree unlock <literal-path>` followed by ordinary non-force
`gwt rm <literal-path>`, only after current proof establishes all of the following:

- Current `gwt finish-status` confirms `not-enrolled`; the task-owned checkout
  is finalized, its source is clean and merged or superseded, and no unfinished
  work or shared consumer needs it.
- The canonical owner, registration, and exact lock identity match the known
  GWT creation operation. `not-enrolled` alone does not prove this.
- No active creator, lifecycle operation, checkout/admin holder, or recovery pin
  remains.

Recheck the exact lock reason/identity and holder visibility immediately before
unlock; changed identity/reason, live activity, or incomplete visibility retains
the checkout.
Existing approval for that exact recovery remains valid across turns; do not ask
again unless the target or approved scope changes. Verify checkout and admin
registration absence plus preservation of the owner and other worktrees after
removal. A refusal retains the checkout; an uncertain removal
stays `unknown` and must not be retried automatically. This exception permits no
manual lockfile/ledger edits, force removal, adoption, or blanket unlocks.

Unfinished or unknown source, active owners, unknown commits, other locks, active
recovery pins, or unresolved ownership require retention. Routine finalized
task artifacts do not, even when ignored or untracked. Native non-force removal
preserves branches unless its explicitly authorized contract says otherwise.
Do not start broad maintenance, clear other locks, or remove other sessions' checkouts.
Never retry an uncertain removal automatically or label an unknown result retained.

## Inputs
- Branch name (required)
- Optional start-point (branch/tag/commit)
- Canonical owner and configured managed root

## Outputs
- New linked worktree on the target branch.
- Verified owner, managed path, registration, branch, and exact base.
- Remote freshness status and dependency compatibility evidence.
- Explicit `retained`, `blocked`, verified `removed`, or unresolved `unknown` outcome.

## Flow

```mermaid
stateDiagram-v2
    [*] --> ResolveOwnerAndRegistrations
    ResolveOwnerAndRegistrations --> ReuseOwnedCheckout: exact task ownership matches
    ResolveOwnerAndRegistrations --> QualifyOwner: new checkout needed
    QualifyOwner --> RepairSameOwner: authorized repair needed
    RepairSameOwner --> QualifyOwner: repair changes evidence
    QualifyOwner --> ReportBlocked: no qualified owner or unresolved refusal
    QualifyOwner --> ChooseLifecycle: healthy owner and verified base
    ChooseLifecycle --> CreateEnrolledWorktree: required, requested or qualified finish route
    ChooseLifecycle --> CreateWithWrapper: ordinary permitted or repository-native lifecycle
    CreateEnrolledWorktree --> VerifyCheckoutAndDependencies: enrollment recorded
    CreateEnrolledWorktree --> ReportBlocked: creation or enrollment refuses
    CreateWithWrapper --> VerifyCheckoutAndDependencies
    CreateWithWrapper --> ReportBlocked: wrapper refuses
    ReuseOwnedCheckout --> VerifyCheckoutAndDependencies
    VerifyCheckoutAndDependencies --> DoTask: qualified
    VerifyCheckoutAndDependencies --> DoTask: code-only work can proceed
    VerifyCheckoutAndDependencies --> ReportBlocked: required execution unavailable
    DoTask --> ReportRetained: selected route report-only, missing current authorization or qualification
    DoTask --> RecordFinish: enrolled, matching PR work complete, task and host authorized, deployed helper qualified
    DoTask --> CancelOwner: superseded or cancelled without matching PR
    CancelOwner --> NativeCloseout: separately authorized and qualified finalized native route
    CancelOwner --> ReportRetained: native closeout unavailable or concrete blocker
    RecordFinish --> ReportRetained: report-only, required native capability missing or concrete blocker
    RecordFinish --> SignOffOwner: older helper requires explicit release
    RecordFinish --> EvaluateRelease: completion includes owner signoff
    SignOffOwner --> EvaluateRelease: supported explicit release
    EvaluateRelease --> ReportRetained: report-only, pending proof, owners, pins or native guard
    EvaluateRelease --> ReportRemoved: qualified native removal verified
    EvaluateRelease --> ReportUnknown: incomplete removal or missing readback
    EvaluateRelease --> NativeCloseout: present checkout, separately authorized qualified manual route, exact published-ready proof admitted, all owners released, no pins
    DoTask --> ReportRetained: expected enrollment missing and recovery gates unmet
    DoTask --> RecoverCreationLock: unenrolled creation lock, exact approval and proof
    RecoverCreationLock --> ReportRemoved: recovery and non-force removal verified
    RecoverCreationLock --> ReportRetained: unsafe lock or concrete refusal
    RecoverCreationLock --> ReportUnknown: incomplete removal
    DoTask --> NativeCloseout: ordinary or repository-native checkout, authorized and qualified native route
    DoTask --> NativeCloseout: authorized finalized task and qualified native route, including disposable artifacts
    NativeCloseout --> ReportCheckout: native admission and current ownership checks pass
    NativeCloseout --> ReportRetained: concrete native admission blocker
    NativeCloseout --> ReportUnknown: incomplete removal or missing readback
    ReportBlocked --> [*]
    ReportRetained --> [*]
    ReportCheckout --> [*]
    ReportRemoved --> [*]
    ReportUnknown --> [*]
```
