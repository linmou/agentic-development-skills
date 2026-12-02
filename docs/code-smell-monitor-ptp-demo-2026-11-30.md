# `code-smell-monitor` meta-skill on PhishingTrainingProgram (2026-11-30)

Intent: record the first real bootstrap → review → refresh run of the `code-smell-monitor` meta-skill (issue #28). The run focuses on the static data-access and redundant-execution workflow, so later changes can be compared with it.

## Setup

- **Target:** `linmou/PhishingTrainingProgram` at `d167615` (default branch `no_sign_up`), in a fresh worktree on branch `chore/code-smell-monitor-child-skill`. The child skill is committed there as a single commit, `f6917b4` (the branch was squashed on 2026-12-01). No application, CI or configuration file changed.
- **Upstream:** this repository's stacked branches for #28 (contract `1.1.0`). The first child version resolved the shared scripts through `CODE_SMELL_MONITOR_HOME`; see *Update 2026-12-01* for the self-contained child that replaced it.
- **Environment:** `--install never`. TypeScript resolves from the main checkout's `tutor-system/node_modules`, which the worktree uses through an untracked symlink. System `python3` 3.9 ran the generated commands. The analyzer scripts on this path did not need 3.10 features; the documented minimum stays 3.10.

## Bootstrap

1. `child_skill.py discover` found three nested package roots: `tutor-system`, `tutor-system/functions` and `evals/web`. It also found 154 JS files plus a few TS and Python files outside any package (`evals`, `scripts`, `tests`, `tools`, `plan`), PTP's existing `.agents/skills` convention, two `tsc` configs and the CRA `eslintConfig` embedded in `tutor-system/package.json`.
   - Discovery initially missed the embedded config and the files outside packages. Both are fixed in this PR.
2. The agent read `AGENTS.md`, `tutor-system/AGENTS.md`, the BMAD architecture spine, `RoomContext.md`, `message-feedback-loading.md` and the scalability roadmap. It recorded five constraints, each with its exact source location and the repository's own authority:
   - `bounded-history-reads` and `learning-progress-refresh`: architecture spine (status *final*), lines 127–128.
   - `message-reconciliation-scan`: a documented, intentional full keyset scan.
   - `feedback-read-contract`: a documented batching and paging contract.
   - `read-path-scaling`: recorded as *proposed* intent, with a conflict against the current documented scan.
3. Query APIs, each with a descriptor:
   - `supabase.from(table)`.
   - The `assessment-api` gateway, `this.request(operation, …)`. Operations are classified from `ASSESSMENT_API_OPERATIONS`, and the gateway is marked `bounded_by_server`.
4. Render and validation:
   - `render`, `validate --run-fixtures` and `check_contracts.py <ptp>/.agents/skills skills --callee code-smell-monitor` all pass.
   - Re-rendering from the recorded spec wrote nothing.

## Review through the child

Each run started with the child's freshness check, which reported `fresh`. Each then ran the child's scope command unchanged. In this first child that check was the parent's `stale` command; children are self-contained since the 2026-12-01 update below.

| Scope | Result status | `data_access` | Data-access candidates |
|---|---|---|---|
| `services` | `incomplete` | covered | 27 |
| `room-state` (`contexts`, `hooks`) | `incomplete` | covered | 7 |
| `pages` | `incomplete` | covered | 4 |

The statuses are `incomplete` for two reasons:
- Generic tools are unavailable under `--install never`: `jscpd`, `knip`, `madge`, `depcheck`, `gitleaks`, and the Python tools triggered by `src/services/test_aiService.py`.
- `tsc_no_emit` failed with exit 2.

The report never calls these scopes clean.

### Findings after source validation (all `static_risk`)

| ID | Location | Mechanism | Disposition |
|---|---|---|---|
| F1 | `tutor-system/src/contexts/useRoomMembership.ts:261` | `n_plus_one`: on room join or reload, one serial `process_message` gateway call per persisted student answer (`for…of` over messages). | Supported, medium. The code comments call it an idempotent replay. Batching would need a server operation. |
| F2 | `tutor-system/src/services/checklistService.ts:106,109` | `n_plus_one`: serial `analyze_message` per message up to the focus index, called twice for messages that are not yet processed. | Supported, medium. A completed-ID cache limits repeats. |
| F3 | `tutor-system/src/pages/StudentView.tsx:28,68,117` | Learner landing page reads all active rooms (`*` plus a tutor join) and all active student sessions across every room, then narrows the list client-side with `filterRoomsForStudentList`. | Supported, medium–high. Payload grows with platform-wide rooms and sessions. No query plan exists, so no scan count is claimed. The detector found the reads; source review found the helper-based narrowing. |
| F4 | `tutor-system/src/services/roomLearningStatusService.ts:27–38` | `loop_read` and `unbounded_read`: dashboard status works in 100-room chunks, and `readAllRows` pages every matching row. | Low. Matches the bounded dashboard read model in `spec-gh-118-119`. |
| F5 | `tutor-system/src/services/supabase.ts:629,711` | `over_fetching`: per-message feedback rows narrowed by type in the client. | Low. Only one message's rows are involved. |
| F6 | `tutor-system/src/contexts/useRoomMembership.ts:223,290` | `unbounded_read`: participants `.in(ids)`, and the room's `ai_suggestion_feedback` for tutors. | Low. Both are bounded by the room. |

### Candidates matching documented intent (not reported as issues)

- `roomMessageSync.ts:17` (`loop_read`, paged): the documented full keyset scan (`message-reconciliation-scan`). The proposed roadmap replacement is intent only.
- `supabase.ts:532` (`loop_read`, paged): the documented feedback paging contract.
- `useChecklist.ts:350–358` and `RoomPagePost.tsx:774` (`loop_read`): `do … while (request.pending)` re-run loops. They implement the coalescing required by `learning-progress-refresh`. The detector labels them "chunking or polling"; this is a known limitation.
- The `StudentView.tsx:68` and `AuthContext.tsx:240` retry loops are correctly not reported.

## Refresh

- **Unchanged inputs:** `spec` followed by `render` → `written: []`.
- **Governing-source edit:** appending to `tutor-system/docs/RoomContext.md` → `stale`, affected blocks `constraints` and `rules`. Reverting → `fresh`.
- **New analyzer config:** adding `tutor-system/knip.json` → `stale` with `structure_changes.analyzer_configs.added`, affected blocks `analyzers` and `coverage`. Removing it → `fresh`.

## Detector calibration driven by this run

- **Noise from the first run:** it counted test files, and reported keyset paging, retry loops and chunked `.in()` batches as N+1. Changes:
  - Test files are now skipped by default.
  - Only collection loops count as `n_plus_one`.
  - Counter, `while` and `do` loops count as `loop_read`; retry loops are ignored.
- **Gateway calls:** descriptors gained `read_resources`, `write_resources` and `bounded_by_server`, and `n_plus_one` now covers writes. This made the gateway pattern behind F1 and F2 expressible without a project-local detector.
- **No local detector added:** nothing in PTP needed one beyond the descriptors. The local-detector path is covered by offline tests and the eval fixture instead.

## Limitations

- Every finding is `static_risk`. PTP checks in no trace, query log or query plan; the feedback benchmark counts client requests against a simulated network.
- The detector misses narrowing through helpers (F3) and values not bound by `await` destructuring or assignment. It cannot tell coalescing re-run loops apart from polling.
- The eight agent-behaviour eval scenarios in `skills/code-smell-monitor/evals/` are defined, and their setup is tested deterministically. Only this PTP run has been executed by an agent so far.

## Update 2026-12-01: self-contained child

The child no longer depends on `code-smell-monitor`, matching how pstack's generated verification skills work. Refresh (`spec` → `render`) moved the PTP child to the new format:
- It copied 11 scripts and 7 guides into the child.
- It replaced the `upstream` block with a `toolkit` block in place.
- It dropped `metadata.requires` and the call examples.
- `validate` passes.

The `room-state` review then ran with `HOME` set to an empty directory and `CODE_SMELL_MONITOR_HOME` unset, so no installed skill was reachable:
- The child's freshness script exited 0, and its scope command exited 0.
- Every analyzer command ran from the child's `scripts/`.
- The 7 data-access candidates were identical to the earlier run.

## Update 2026-12-01 (audit fixes and script/agent rebalance)

Multi-reviewer audits surfaced child hygiene issues alongside over-reliance on hardcoded script-injected gaps. After refactoring:
- `spec.gaps` remains repository-specific and agent-judged (6 clean PTP gaps: `javascript outside package roots`, `typescript outside package roots`, `python`, `architecture graph`, `edge-functions resolution` and `ai-api invocations`, with no `.specify`, shell-helper or test-file stack noise), while the *Data access* tables display factual `scripts/data_access.cjs` detector columns per query API and entrypoint.
- Frontmatter parsing preserves nested `metadata` lists, block scalars, flow values and comments across refresh, and `validate` checks self-containment without rejecting repository script paths.
- Committed bytecode is removed and `__pycache__/` is prevented via `sys.dont_write_bytecode = True` and a generated `.gitignore`.
- Governing documents and structural source directories are fingerprinted for self-contained freshness.

The `services`, `room-state` and `pages` review runs in a sanitized `env -i` environment with empty `HOME` and no parent reachable still give the same 27, 7 and 4 candidates, with data-access status `covered` and no unmatched descriptors or unanalyzed languages. The PTP branch is squashed to one commit, `f6917b4`, so its history never contains bytecode.
