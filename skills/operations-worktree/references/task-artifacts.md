# Task Checkpoints And Artifacts

Use the task's existing state or result channel. Do not add a supervisor,
telemetry daemon, or persistent receipt tree merely to say that nothing was
retained.

## Agent History Is Not Task Scratch

Codex and Claude history is off limits to deletion. Preserve conversations,
transcripts, sessions, thread-history databases, history indexes, and associated
WAL/SHM files needed to preserve that history. Active or idle state, age, size,
task finalization, and general cleanup or task-discard authorization do not
change this boundary. Do not truncate, purge, reset, destructively rotate or
compact, or drop history as a cleanup or recovery workaround.

Independently proven separate disposable task caches remain eligible under
their existing lifecycle. If history or state cannot be distinguished from
cache, preserve it. The artifact-disposal rules below do not override this rule.

## Default

- Return ordinary audit and discovery results through stdout, stderr, structured
  JSON, or an existing required task-state store.
- Use files when they simplify the work, including unattended runs. Prefer one
  private directory inside the task worktree for scripts, logs and tool payloads.
  Verify once that Git ignores it and the path stays local without symlinks.
  Reuse it across commands. Keep required continuation output separate in the
  worktree's existing source, build or proof location.
- Avoid `/tmp` for routine scratch. When no suitable worktree path exists or
  a tool requires platform temp, use private `mktemp` or `tempfile` storage.
  Scope cleanup to its lifetime with a trap or finally block and preserve
  the exit status. Never create a checkout solely for scratch.
- Respect fixture, socket/IPC, app/session and source-capsule contracts. Leave
  global `TMPDIR` alone. After the last consumer exits, clean up your directory
  before signoff. Remove only empty parents you created with `rmdir`.
- Create no persistent artifact root unless retention is required or explicitly
  selected.
- Preserve the original owner, failure, exit status, and user-owned paths when
  checkpoint or artifact delivery fails.
- Once required validation and delivery are complete, or the owner explicitly
  cancels or supersedes the task, routine logs, receipts, test captures, proof
  archives, build output, and checkpoints are disposable. Normal owner closeout
  removes them without a new cleanup approval, archive, copy, or publication,
  unless the user asked to keep them. Explicit user discard overrides an
  earlier task-local keep choice.
- Protect unfinished source/recovery, live owners, credentials, other-owner
  data, shared dependencies, and actual release/customer deliverables. A file
  named evidence or recovery does not establish an ongoing obligation.
- Satisfy genuinely required evidence and deliverable contracts before disposal.
  Retain output only for a named requirement or unfinished consumer, with an owner and release condition.

## Declared Retention

Only when an actual deliverable or continuation need requires retained output,
declare before expensive work:

- artifact root and owner;
- source and input identity;
- output kind and required or optional status;
- maximum retained files and bytes;
- named consumer or requirement, responsible owner, and release condition;
- approved publication destination, when one exists.

Routine maintainer validation needs its proof before finalization, not a
permanent artifact store. Do not add an artifact budget, destination, manifest,
or handoff as a prerequisite to ordinary validation or finalized task cleanup.
End retention when the named need ends; use the existing task result channel
instead of creating a second cleanup ledger.

Keep temporary scratch separate from retained evidence. Refuse the optional
stage before work when its declared budget or destination is invalid. Report
`artifact-budget-exceeded` without hiding the original failure.

Store a small checkpoint in the existing task-state route when continuation
needs it. The checkpoint should contain the task owner, source/input identity,
acceptance criteria, completed phases, last material artifact, external
blocker, failure fingerprint, retry allowance, and the event that permits a
retry. An unchanged blocker must not create another root, worktree, lease, or
download.

## Reuse And Ordering

- Reuse immutable large inputs, inventories, and completed evidence only when
  their source/input identity still matches.
- Keep one canonical large output and use compatible references or derived
  views. Do not duplicate bytes or share mutable hard links across runs.
- Publish explicitly required release, security, hardware, or customer deliverables
  before optional profiling, long handover, or lease expiry.
- Verify checksum and retrieval from the already approved destination before
  treating publication as complete.
- If required publication fails, preserve the expensive local result and block
  only the optional follow-on phase.

For OpenClaw, its current repository instructions and native lifecycle state
remain authoritative. This contract is an adoption pointer, not a replacement
for exact-head, release, security, or owner checks.
