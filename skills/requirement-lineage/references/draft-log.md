# Draft log

Intent: record how the skill changed and what observed practice caused each change, so revisions stay grounded in real runs.

| Date | Change | Observed in |
| --- | --- | --- |
| 2026-10-22 | Initial draft. Steps 1–7 written from practice; steps 8–12 planned. | PhishingTrainingProgram, worktree `rebuild_docs_by_BMAD` |
| 2026-10-22 | Step 8 rewritten from practice: AI-job table, scripted coverage check, citing child-only rules on boundary requirements, fixing companion section references. | Same run, PRD restructure into Parts A–C |
| 2026-10-22 | Ground rule added: each artifact traces only one layer up and one layer down, with full paths. | Owner correction: root children table listed behavior specifications; PRD table lacked file paths |
| 2026-10-22 | Rule added: volatile facts live in the more concrete file, links point from concrete to abstract (layers.md rule 7). | Owner correction: I added "Known gap" lines under PRD requirements although the addendum's Related column already linked gaps to requirements |
| 2026-10-22 | Step 5: the legacy crosswalk covers functional requirements; non-functional requirements are implied and need no complete crosswalk. Gaps are listed with links to the requirements they affect. | Owner correction on a reviewer finding (missing NFR crosswalk rows) |
| 2026-10-22 | Step 9 rewritten from practice: evidence sweeps, adopted/target/assumption tags, four reviews, fix contract defects in the contracts, blind inference test. | Same run, architecture spine and the blind test of the PRD and constitution |
| 2026-10-22 | Blind inference test moved from step 9 to the end of step 8 (a contracts check, not an architecture check); lighter: one or two readers, only the questions reviewers marked silent or conflicting. Reviewer findings carry a "settled by the layers above?" line. | Owner question: is the test needed at the architecture stage? |
| 2026-10-23 | Step 10 written from practice: carry consequences not headlines, guard mapping by a reader, test debt in the addendum, and an audit of each epic against its upstream by calling the `review-with-multi-debate` skill (the audit procedure itself is not in this skill). | Same run, transfer-assessment pilot epic; owner correction not to embed another skill's procedure |
| 2026-10-24 | Step 10: test debt and guard findings live in each epic's addendum, linked to epic rules; the contracts' addendum keeps only behavior gaps and open owner questions. A third audit sorts failing guards by the stage principle (needed now vs deferrable); deferrable guards against mandatory contract rules become policy-level open questions. | Owner: "why not epic addendum?"; the guard audit gave no priority until P6 was applied |
| 2026-10-23 | Step 10: guard defined (named check, runs, fails, runs the owning role, may mock the rest); a second epic audit, against the code, checks each guard runs its clause's owner unmocked and asserts the requirement. A part label on the guard line was rejected as not enough. | Owner questions on mocks; a supervision guard mocked the whole room context, yet passed three upstream reviewers |
| 2026-10-23 | Rule 7 extended: the architecture spine holds rules and roles only; names, stack, structure and diagrams go in a seed companion; module interactions live in the epics' touch points. Step 9 updated. | Owner: "downstream is prone to change, upstream is more consistent" |
| 2026-11-02 | Steady state: cascade for a new root rule, and a seven-step loop to follow a code merge (find the owning requirement, re-point renamed guards, check the upward trace, record closed gaps and new evidence, separate commit). | Constitution R9 cascade (2026-10-27); three `no_sign_up` merges, one of which renamed a cited guard test and added FR-54 on another branch without an initiative citation |
| 2026-11-02 | Run progress removed from the skill's status line; progress lives in the project's decision log, and each step starts by checking earlier steps' "Done when" against the repository. Step 10 gains a "Done when" (every epic audited upstream and against guards, after its last edit). | The status line claimed steps 1–10 done; checking found the upstream audit run on 4 of 10 epics and 2 of those stale. Owner: "a bad design that stores status in the skill; it should be governed by the repo" |
| 2026-11-02 | Steady state: "A new root rule" generalized to a seven-step requirement-change loop (place, record, map footprint, top-down edits, scoped review, built vs planned, close); added an altitude and provenance check that applies the layers.md table (sharpened: no mechanism words or single-feature rules at the root) and rule 6 (widened from principles to constraints, priority rules and contract requirements), and a rule for bottom-up collisions. The table already existed but no step or audit applied it. | A staging attack accepted as gap G-2 collided with constitution R9; tracing it showed C3 and C5 were feature rules at root level, drafted on 2026-10-22 without an owner decision, and copied faithfully by every later audit |

## Observations from the first run

- Reviews of the architecture spine found contract defects (silent rules, internal conflicts); the owner asked why requirement questions appeared in the architecture step, so keep requirement decisions and architecture decisions in separate lists.
- Two sweeps disagreed on one fact (who writes the Guard flag); checking the code settled it, and the second sweep was right.
- The owner rejected a rule that came from a review (an owner operation to withdraw a sent assessment) on a principle (ease of use, avoiding learner confusion); a proposed fix must be checked against the root principles before it goes into a spine.

- Specs named "normative" plans that existed only as untracked files; step 1 must follow authority claims to tracked files.
- Comprehensive story-level baselines for built work were rejected in favor of capability epics with invariants; stories only for new work.
- The owner hand-edited the draft between rounds; merge those edits before applying answers.
- The owner restricted edits to one document mid-run; "edit only the named artifacts" became a ground rule.
- A glossary audit found an undefined central term, a definition that contradicted its use, and a term colliding with a UI label.
- Owner questions about behavior ("is Covered triggered by passing?") were answered by checking code first.
- The root constitution was first drafted with AI-tutoring principles; splitting duties by verification method moved AI behavior to child constitutions and left boundary requirements in the contracts.
- Bottom-up mapping of requirements to principles exposed a missing principle (data for continuous refinement) and two principles too narrow (supervision limited to AI; ease of use without cognitive burden).
- "Quick implementation" as a principle needed an explicit limit (no shortcut whose failure causes immediate harm, such as leaked credentials).
