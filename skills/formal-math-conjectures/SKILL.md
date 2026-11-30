---
name: formal-math-conjectures
description: Solve or reduce hard Lean 4 targets in DeepMind formal-conjectures and Left to Solve. Run a finite batch or an explicitly continuous research campaign, verify proofs and land eligible contributions.
license: MIT
metadata:
  source: "https://github.com/vincentkoc/dotskills"
---

# Formal Math Conjectures

## Purpose

Select an unclaimed Lean 4 target, prove it or reduce it to a precise remaining question, and replay the result. Publish eligible work to the authorized notebook or host project.

## When to use

- The owner asks to work on Lean conjectures, formal-math problems, formal-conjectures, Left to Solve, Compfiles, or similar formalization projects.
- The owner asks to run, resume, or orchestrate a formal-math research campaign.
- You are choosing a project and need its AI policy, claim rules, and skip conditions.

Do not use this skill to open unsupervised PRs against Mathlib. Do not use it to publish solutions to evaluation benchmarks such as PutnamBench.

## Workflow

1. Use the requested cap, or start a small batch by default. An explicit request to keep working continually selects continuous mode. Start immediately and use the continuation rules below. Hold at most two Left to Solve leases across the campaign.
2. Set up Lean 4 only if this machine does not already have a working toolchain. See Setup below. Read the selected host’s [commands and policies](references/projects.md).
3. Pick a project from that catalog. Prefer work the owner named; otherwise pick a project that still has unclaimed, policy-compatible targets.
4. **Pre-claim check.** Skip the target if anyone already has a solution or an in-flight PR. Search all of:
   - Open *and* closed pull requests and issues in the *target* repository (title, declaration name, OEIS id, Erdős number, file path).
   - Left to Solve's [solved index and category fallback](references/projects.md#left-to-solve) and [Open Math Agents pull requests](https://github.com/lefttosolve2/open-math-agents/pulls). Search open and closed PRs by the paper ID or top-level problem name alone, newest update first, before adding method or subproblem terms. Repeat that broad search before publishing a claim that the target is open. A recent proof can precede its solved-index entry. A proof merged there counts as already solved, even when the same statement is still `sorry` upstream in `google-deepmind/formal-conjectures`. [formal-conjectures#8406](https://github.com/google-deepmind/formal-conjectures/pull/8406) duplicated statements already proved in open-math-agents; do not repeat that.
   - If GitHub rejects the Open Math Agents repository qualifier, resolve its stable repository ID with `ghx --no-cache api repositories/1471973920 --jq .full_name` and repeat the search with the returned `repo:` value. A redirected PR URL can work even when search rejects the former name.
   - Look up the indexed declaration ID when a tracker returns `unknown_problem`. For example, Left to Solve drops Lean’s `«»` around arXiv identifiers. Confirm matches against the statement and the linked proof.
   - Inspect relevant open PRs on the host and linked proof projects at their head commits. Search their changed Lean files for the proposed helper or construction as well as the named target. GitHub’s default-branch code search can miss a proof embedded in a related PR. If a helper overlaps, credit it and choose a distinct remaining step.
   - Check the personal notebook, active assignments and proofs awaiting release. Compare declaration types and unfold the definitions they use. If a queued theorem already implies the proposed result, reuse it and any matching replay receipt. Preserve its release order.
5. For hard problems, read the pinned statement and its primary source. If the paper has changed, compare the pinned and revised claims clause by clause. When the target depends on a published theorem, also check later papers citing it. Read their current theorem statements and compare constants, assumptions and conclusions before choosing which bound to formalize. Cite the version and exact coverage, including a single inequality of a two-sided conjecture. Extend the strongest applicable result or isolate a missing hypothesis that would imply the target. Record the precise implication, construction or counterexample being attempted. Test values alone rarely advance a research question.
   - When the proof changes mathematical language, search the equivalent statement in that field before describing it as new. For example, “five independent binary relations” becomes “corank five”, and a deletion-minimal obstruction to two linear functionals is a “minimal 2-block”. These terms lead directly to [Oxley’s Theorem 3.6.4](https://ora.ox.ac.uk/objects/uuid%3A7c99a546-32d3-4206-a3a1-25c60fe7cf72/files/m05e3c0de751ad84ff55ab72e27c183f3). Credit the mathematical result and state what the Lean proof or application adds.
6. Claim or start work only after the pre-claim check is clean. Follow that project's claim protocol (comment to claim, `tools/oma.sh next`, and so on).
7. Prove or formalize on a branch off a freshly fast-forwarded default branch. For `open-math-agents`, fetch and fast-forward the owner's fork `main` from upstream before branching; the fork can lag by hundreds of commits. Keep the change scoped: one problem, or a tight cluster of tests and variants, per PR.
8. Check before opening a PR:
   - Before freezing sources for a long kernel replay, include new Lean files in the whitespace check. Stage just the intended proof paths with `git add -- <paths>`, then run `git diff --cached --check -- <paths>`. If the files need to stay unstaged, check their contents directly. Plain `git diff --check` skips untracked files.
   - `lake build` the changed file(s).
   - No `sorry` or `admit` in changed declarations, unless the project is a statement repository and the leftover `sorry` is the intended open conjecture.
   - `#print axioms` of new proofs lists only `propext`, `Classical.choice`, and `Quot.sound`.
   - For Left to Solve, run `tools/oma.sh check` and beat the lease; release honestly (`too_hard` or the matching reason) rather than sitting on a stuck problem.
   - For a large lemma, split it with `tools/oma.sh reduce` (or the project's equivalent). Each reduction hypothesis must be self-contained: the Left to Solve linter forbids one hypothesis referencing another. Keep a `NOTES.md` per deep target. Prepare the proof file for each hypothesis before the reduction PR merges, so it can be submitted as soon as the steps exist.
9. For an authorized host submission, repeat the pre-claim check immediately before submitting. Open a **full** (non-draft) pull request when the result meets that host’s contribution rules. Disclose AI assistance the way that project requires. Do not write AI-authored review comments or Zulip messages. Track review and respond; do not open a second PR for the same target.
10. **Update the contribution catalogue.** After opening or merging a pull request, closing one, or posting a dead-end note, update [vincentkoc/solved-conjectures](https://github.com/vincentkoc/solved-conjectures). Pull the local clone with `git pull --ff-only`. Verify the status with `gh pr view` (or the Left to Solve note id) immediately before writing it. Run the catalogue's add-entry script to upsert the index and regenerate the README (columns: Project, Problem/step, Status, PR). Copy Lean files into the proofs directory for merged or open proofs (and for a superseded proof that is still ours). Do not put names, emails, timezone, location, or local paths in the catalogue; the public GitHub handle is enough, and dates are plain `YYYY-MM-DD`. Commit with signed commits and push `main`. The exact command is in [the catalogue update procedure](https://github.com/vincentkoc/solved-conjectures/blob/main/scripts/README.md).
11. Report the checked declaration, exact coverage, remaining gap and landed commit or PR. In a finite batch, stop at the cap. In continuous mode, take the next eligible step without awaiting a reply.

### Continuous research

- Resume from the live notebook, active branches, PRs and leases. Give each worker a distinct target, worktree and result directory. Keep the problem name, upstream revision and next mathematical question with its proof. If the owner names tmux panes, verify the current pane ID and foreground program, submit the literal assignment once, and confirm the worker received it. Never reconstruct a dispatch from shell history. Pass the verified pane ID explicitly to later commands such as `tt title "$pane_id" "workstream"` and `tt sync "$pane_id"`. Shells launched by a shared app server can inherit another client’s `TMUX_PANE`.
- When workers share a worktree lifecycle lock, give all lanes on that host the same queue or a separate campaign-owned lock for native enrollment and closeout commands. Keep proofs running in parallel. Set the outer wait longer than a measured native checkout on the same volume. If the wait expires before GWT starts, check registration once and wait for the observed holder to change before retrying. A busy enrollment can leave the new branch and checkout already registered. Inspect their state before retrying.
- When the owner requests a native `/goal` for workers, set it in each existing assigned thread. Check its thread ID, objective and active status. Give the goal the research scope and landing criteria, so a single merge leaves the campaign active. Once verified, retire any campaign-owned mechanism that sends continuation prompts to those threads. Keep ongoing proofs and PRs in place.
- Replay the saved Lean file using the pinned dependencies. When reusing a cache from a different checkout revision, verify the toolchain, dependency pins and relevant upstream sources. If a shared checkout moves during a run, recover changed sources from the pinned Git blobs in the task’s dependency root. Rebuild and kernel-check the changed modules and their transitive importers in the active graph, including umbrella modules. A worker can reuse that rebuild after matching the pinned sources, imports and complete object families. Put the qualified roots first on `LEAN_SRC_PATH` and `LEAN_PATH`, then verify the compiler resolves every project source there. Keep earlier receipts tied to their original inputs. Check the theorem’s type against the upstream definitions, its quantifiers and its axioms. Distinguish a solved host declaration, a known theorem newly formalized, a conditional implication and a partial bound.
- When an external proof keeps a needed definition or lemma `private`, append a small `namespace` and `export OriginalNamespace (helper)` to a replay copy of its pinned source. Import that module in the caller. `export` preserves the original definition, so lemmas about it still rewrite matching expressions. Check the original blob before appending, keep its license and credit, and replay the caller as a separate module. [Checked source appendix and replay instructions](https://github.com/vincentkoc/solved-conjectures/blob/09d6cf6b59f29eaf7f13aca65d3ae5591096b34b/research/green/WEIGHTED-CUBE-SEPARATORS.md#sources-and-replay)
- For a transitive source manifest, follow the paths returned by `lake env lean --src-deps FILE` recursively and deduplicate resolved paths before checking their Git blobs against the pin. Quoted Lean name components can contain literal dots. For example, `Arxiv.«1104.1579»` resolves to the directory `Arxiv/1104.1579`. Include root-level FC modules such as `FormalConjecturesUtil.lean` when Lean resolves them. For a signed notebook revision, read its path and blob IDs with one `git ls-tree -rz REV -- research`. Match every replayed path. Verify the complete path set inside the process that reads the manifest. Return its count, digest and any mismatches. A tool can shorten a path list while preserving valid JSON. If the manifest uses SHA-256 of file contents, send the matched IDs to one `git cat-file --batch` process and hash each size-delimited blob. To verify the squash and current main, compare the same paths and blob IDs in their trees.
- When several proofs use the same large external theorem, assign its pinned build to one worker. Share the checked import paths, source manifest and axiom report. Record the output files each pinned module emitted and match their hashes when reusing a build. On Lean 4.33.1, `LeanChecker.replayFromImports` checks the last available part of a split module. An exported `.olean` alone can pass while private declarations go unchecked. Before replay, verify the original `.olean`, `.olean.server` and `.olean.private` parts and retain any emitted `.ir` and `.ir.sig` files. If a part was omitted, restore it from the checked build and replay that module and any consumers whose dependency receipts changed. Each consumer checks the theorem against its own definitions and replays the application. If two dependency revisions contain different sources under the same Lean module name, build the application with only the compatible revision on its search path. [Worked Bombieri–Vinogradov application](https://github.com/vincentkoc/solved-conjectures/blob/1f716355b7a82293e2104e77772d6a567744e8b0/research/arxiv/theta-sum/UNCONDITIONAL-PRIME-WINDOWS.md#external-proof-and-reproducibility)
- When rebuilding compatible pinned modules under the same top-level import prefix, write their `.olean` files into one temporary root with their original module paths. On Lean 4.33.1, if two `LEAN_PATH` entries contain `FormalConjectures/`, the first directory shadows the second. Verify the layout by importing the required declarations’ modules together.
- When an independently rebuilt `.olean` hash differs, compare the source and dependency hashes. If they agree, compile the affected module from the original source path into a separate output directory. Lean can embed that path in an object. Record whether the hashes then agree and replay the exact module in the kernel.
- For a module with several claimed results, match each full declaration name to its `#print axioms` report, including trailing primes such as `f'`. Lean resolves names in the active namespace. For example, inside `namespace Example`, `#print axioms Perfect.sidon` can report `Example.Perfect.sidon`. Compare the name Lean prints with the intended declaration. If a report is missing, query the fully qualified declaration from the compiled module and check its axioms.
- For a note with multiple Lean code blocks, match each expected module to exactly one block by its declared namespace or source label. Compile each selected block under its module name and check its own named axiom reports. A first-match search can replay the same block twice. [Two independent modules in one note](https://github.com/vincentkoc/solved-conjectures/blob/dc4b5a1bc695431df47943f8fe0fe67ae1d9862a/research/arxiv/theta-sum/DOUBLE-EXPONENTIAL-TAILS.md)
- For a notebook proof, set `runner="$PWD/scripts/replay-research"` at the notebook root. From the pinned Formal Conjectures checkout, run `lake env python3 "$runner" ModuleName`. Supply the filename stem of each result you changed. The runner discovers its imports, rebuilds the closure and checks each compiled module in a fresh kernel process. Omit module names for a full notebook replay. For separate dependencies checked with `leanchecker -v`, run one name at a time and inspect the matches. Lean 4.33.1 treats CLI names as prefixes. To inspect flags, read `src/lean/LeanChecker.lean` under the pinned toolchain prefix. Running `leanchecker --help` on this version selects the default target and can scan every object on the search path.
- For a supplemental `replayFromImports` check, load `LeanChecker` from the toolchain and restore the compilation search path with `Lean.initSearchPath`. Pass a quoted Lean name for a fixed module. For a name assembled from source path components, use `parts.foldl Lean.Name.str .anonymous`. This preserves numeric filenames such as `FormalConjectures.GreensOpenProblems.«51»`. Run each object in a fresh process.
- Before the first elaboration of a draft module, compare its resolved Lean name and source bytes with the signed base and pending proofs. Rename a conflicting draft and update its imports before building. A draft that shadows a transitive ancestor can create an import cycle in a previously acyclic build. If import-time memory grows unexpectedly, read the resolved objects’ direct imports with `Lean.readModuleData` and track names on the current DFS path to identify a cycle without importing it.
- Before creating a release worktree, trace the queued proof’s imports against its sources and the proposed base. Land any missing queued prerequisite first.
- When a proof imports work from a pending notebook PR, a clean replay can start from that PR’s signed head. Record paths and contents for every source in the import closure, along with the toolchain and upstream pin. Resolve the disposable source root to its physical path before discovering Lean imports. Reuse the replay after merge when the entire manifest matches. Rebuild the affected closure if an input changed.
- A successor proof can reuse an earlier kernel check for an unchanged module. Walk the compiler-resolved imports in dependency order. Match the toolchain and external pins, source path and bytes (including any generated appendix), compiled object hash, named axiom report and receipts for all imports. Rebuild and replay new modules and every dependent of a changed input. Check the current host theorem and report fresh and reused module counts separately. [Worked prime-factor proof](https://github.com/vincentkoc/solved-conjectures/pull/718)
- For a slow bounded quantifier such as `∀ s ∈ candidates, P s`, inspect `#synth Decidable (...)`. Lean can select `Fintype.decidableForallFintype` and enumerate the whole type. For a finset, give `Finset.decidableDforallFinset` local priority at that proof and replay it. In a sixteen-coordinate cube this reduced one check from all 65,536 subsets to the 28 six-subsets of a specified hyperplane.
- If Lean reaches its recursion limit while matching a concrete finite-set count to a general theorem, inspect both types before increasing `maxRecDepth`. Keep the ambient dimensions and counts symbolic in a helper lemma. Rewrite their index equalities there, then instantiate the helper with numerals and `by decide` proofs. This can keep kernel conversion from expanding the finite sets. Replay the concrete corollary. [Dimension-indexed example](https://github.com/vincentkoc/solved-conjectures/blob/765c153c2fe369cb8a47b18b681ee40780e8a249/research/green/Green51CompleteSumsetCount.lean#L79-L93)
- If specializing a generic `Finset.image` or `Finset.filter` lemma times out at `whnf`, check which equality instance Lean chose at the declaration and at the call. Give the generic element type an explicit `[DecidableEq α]` parameter when the construction uses it, then replay the concrete caller at the original heartbeat limit. [Worked image-cardinality lemma](https://github.com/vincentkoc/solved-conjectures/blob/8633407297471a5d352edd6159daa4f8ff1bba82/research/erdos/478/Erdos478ParallelImageFibres.lean#L12)
- If a finite-search certificate strains memory during kernel conversion, split the search into small subtree lemmas. Prove each leaf and combine every child result into its parent inside Lean. Replay the root theorem that connects the exhaustive search to the mathematical statement. [Worked certificate](https://github.com/vincentkoc/solved-conjectures/blob/56839761e078c8a160b124970a080efb6ff315c8/research/arxiv/1104.1579/CunninghamJonesEightySixCertificate.lean)
- If each case is expensive, change what Lean computes. For divisibility in a periodic recurrence, prove the return classes for the relevant primes and count the surviving residues in one period. For an incidence table, encode the blocks through each point as a bitmask and intersect the masks. Connect the smaller calculation to the original predicate in Lean and cross-check the finite counts independently. [Recurrence sieve](https://github.com/vincentkoc/solved-conjectures/blob/e4d1a22604696a1dc982524b8b4088f57372f0c8/research/arxiv/2211.10788/HosoyaPeriodicPrimeSieve.lean) · [Incidence masks](https://github.com/vincentkoc/solved-conjectures/blob/f4a056f4489904b78501a4a6736072bcbf517691/research/erdos/722/Erdos722SmallWitness42.lean)
- Publish to the destination the owner authorized. A checked partial result or long proof can live in the personal notebook under `research/`. Give it a replay command and describe the missing step. Reserve catalogue statuses for actual host events. A notebook merge alone does not establish the upstream conjecture. Follow the host’s current link/registry policy when a proof covers its declaration.
- When landing is authorized, use the destination’s merge workflow. Record the remote default-branch tip once. Verify the merged commit is its ancestor and compare the landed proof files at that tip. For a shared notebook index, compare the contribution’s exact row so concurrent insertions can land independently. Read Git objects from the canonical owner. If an observed commit is missing locally, fetch its exact ID there with `--no-write-fetch-head --no-tags --no-prune`. While a result waits on external review, another independent eligible target can proceed.
- If a personal notebook’s Actions job is waiting for a runner, check the owner’s landing requirements, branch protection and effective rules. When the hosted check is optional and every other check passed, read the current default-branch SHA with `git ls-remote`. The PR base SHA and GitHub’s synthetic merge ref can lag behind it. Build the proposed tree from the observed base and reviewed head with `git merge-tree --write-tree`, then run the workflow commands on that tree with their declared runtime. Use the ordinary merge command with the reviewed head SHA, verify the squash tree, and report the local result and hosted job status separately. Required hosted checks and reviews stay on the host’s normal path.
- When a restricted case yields a numerical bound, use extremal examples to test the constant against the original quantifiers. If the proof needs a structured subset, state its required size and test whether every input supplies it. If an example rules out one constant but the conjecture allows larger ones, strengthen the obstruction or record the surviving range and continue on another target. State exactly which conclusion the example excludes. For instance, a sumset that misses one vector can still contain a large affine subspace.
- After a landing, duplicate or concrete obstruction, release any obsolete lease and select the next research question. Retry a failed approach when new evidence changes it. The coordinator monitors actual worker turns, reuses confirmed free lanes, and stops on owner request, exhaustion of eligible targets, or a blocker affecting every remaining route. Report the last verified outcome and the exact unblock action when applicable.

### Setup

- Install [elan](https://github.com/leanprover/elan), then use the repo's `lean-toolchain` and `lake`. After a clone or toolchain bump, run `lake exe cache get` for Mathlib. If that command stalls, fetch the cache files with parallel `curl` and retry; do not leave a half-written cache.
- Keep the Lean toolchain and Mathlib cache on a fast internal SSD, not a slow external drive. An `env.sh` that exports `ELAN_HOME`, `XDG_CACHE_HOME`, and `MATHLIB_CACHE_DIR` (and, for Left to Solve, `OMA_AGENT` and `OMA_MODEL`) is a good pattern. Example layout on a Mac: `~/formal-math/` for the toolchain, cache, and working clones.
- On macOS, GNU `timeout` is often missing from the default PATH, and Left to Solve's `tools/check.sh` needs it. From `env.sh`, add a directory that contains GNU `timeout` to `PATH` (for example `$FM/bin` if that is where you keep it).
- Tell the owner before the first multi-gigabyte download.

### Policies

- Only full, kernel-checked PRs. No drafts, and no PR that still has an accidental `sorry`.
- Skip a target when someone else already solved it or has an open PR, including proofs that landed in Left to Solve or `open-math-agents`. Repeat that check immediately before submit, not only before claim; other agents race.
- Respect each project's AI policy and CLA. Mathlib bans unsupervised AI PRs — skip it. formal-conjectures follows Mathlib's disclosure rules; first-time contributors may wait on maintainer CI approval.
- Use the owner's GitHub noreply address and signed commits, set per repository only. Never disable `gpgsign` globally.
- After a public contribution (a PR opened, merged, or closed, or a dead-end note), update and push [vincentkoc/solved-conjectures](https://github.com/vincentkoc/solved-conjectures) the same day.

## Inputs

- Owner's target project or a request to keep working on formal math, plus any batch cap.
- A machine with `git`, `gh` signed in as the owner, and enough disk for Lean and the Mathlib cache (about 10 GB).
- Optional: existing clones, an `env.sh`, and the owner's preferred agent and model names for `OMA_AGENT` and `OMA_MODEL`.

## Outputs

- Full pull request URLs for checked contributions, or a clear skip with the conflicting PR or solved-list entry.
- A short batch report: what was attempted, what was skipped and why, Left to Solve desk status, and anything waiting on a maintainer.
- Honest lease releases when a Left to Solve problem is too hard.
- An updated, pushed entry in [vincentkoc/solved-conjectures](https://github.com/vincentkoc/solved-conjectures) for each opened, merged, or closed PR and each dead-end note.

## Flow

```mermaid
stateDiagram-v2
    [*] --> SelectMode
    SelectMode --> VerifyWorkerGoals: owner requests worker goals
    VerifyWorkerGoals --> SelectTarget: goal active in each assigned thread
    VerifyWorkerGoals --> Report: wrong thread or unavailable goal
    SelectMode --> SelectTarget: finite batch or other continuous run
    SelectTarget --> CheckPriorWork
    CheckPriorWork --> Next: duplicate or claimed
    CheckPriorWork --> Prove: eligible
    Prove --> Verify
    Verify --> Prove: repairable proof failure
    Prove --> Next: record obstruction and release lease
    Verify --> ChooseDestination: type and axioms checked
    ChooseDestination --> Next: local result retained
    ChooseDestination --> PublishNotebook: authorized notebook result
    ChooseDestination --> RecheckHost: eligible host contribution
    RecheckHost --> Next: another submission found
    RecheckHost --> Submit: authorized and still eligible
    Submit --> Catalogue: verified host event
    PublishNotebook --> Next: verify landing
    Catalogue --> Next
    Next --> SelectTarget: continuous or below cap
    Next --> Report: cap or no eligible work
    SelectTarget --> Report: owner stop or all routes blocked
    Report --> [*]
```
