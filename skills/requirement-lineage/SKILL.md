---
name: requirement-lineage
description: DRAFT — Build a multi-level, traceable requirement system for an existing project, from a root constitution down to contracts, AI behavior specs, epics and evidence.
disable-model-invocation: true
---

# Requirement lineage

Intent: turn an existing project's fragmented requirement documents into one system in which every requirement has a **lineage** — up to a human-approved root of principles, down to the code or evaluation that verifies it — so new work can be checked against old work before it changes shared behavior.

Status: **draft**, distilled from the first run (PhishingTrainingProgram, 2026-10-22); steps 11–12 are not yet written from practice. Record each revision in [references/draft-log.md](references/draft-log.md).

A run's progress belongs to the project, never to this skill. Record each step's completion as an event in the project's decision log, with the evidence for its "Done when". Before starting a step, check every earlier step's "Done when" against the repository, not against the log or memory; a later edit can undo an earlier step.

The target structure — layers, artifacts, ID and citation rules — is in [references/layers.md](references/layers.md). Read it before step 5.

Ground rules for every step:

- The **owner** decides values, priorities and scope; the agent proposes candidates drawn from evidence and the owner's own decisions.
- Code and live systems are the evidence for current behavior; documents are claims to be checked.
- Edit only the artifacts the owner named in the current request. Report everything else as a proposal.
- Ask the owner in plain, everyday language, a few blocking questions at a time; offer "keep current behavior, revisit later" for the rest.
- Before answering an owner's question about behavior, check it in the code.
- Each artifact traces only the layer directly above and the layer directly below it, with full file paths. The root lists child constitutions, not their specifications; a contract lists the next layer down it hands off to.
- Put volatile facts (gaps, temporary restrictions, technical choices, status) in the more concrete file, linked up to the requirement; never write them into a more abstract file, and never link down from it (layers.md rule 7).
- Log every owner decision, with its date and reason, in the decision log of the artifact it changes.

## Steps

### 1. Survey

Inventory every requirement-bearing source: specs, plans, design notes, agent instruction files, feature files and tests, records, and git history. Classify each as **intent**, **observed behavior**, **evidence**, **process**, or **stale**. Follow every claim of authority ("normative", "source of truth", "ledger") to its target and check that the target is under version control. Record installed tool versions against the latest upstream. List disputed facts that only the live system can settle, and settle them with read-only queries.

Done when every source has one class, every authority claim resolves to a tracked file or is flagged, and every disputed fact is settled or listed as unverified.

### 2. Preserve

Tag the baseline commit. Copy sources that sit outside version control, and sources parked on side branches, into an archive at their original relative paths; verify each against any recorded hash. Write an archive index (origin, reason, hash results) and an agent-instruction rule that keeps agents out of the archive unless a document cites it.

Done when every normative citation in the repository resolves to a tracked file.

### 3. Equip (optional)

When borrowing an external method's skills ([references/borrowed-bmad.md](references/borrowed-bmad.md)): pin them to an exact commit, make the install reproducible from the repository, and patch vendored defects locally with a note on what differs from upstream. Read any migration the tool offers before running it; when it would misclassify the project's artifacts, move them by hand with history-preserving moves instead, then fix relative-link depth and check every link.

Done when a fresh checkout can reproduce the install and every moved link resolves or was already dead.

### 4. Extract

Split the sources into groups by product area and give each group to a parallel reader using [references/extraction-prompt.md](references/extraction-prompt.md). Readers write extracts to files and return short summaries; the drafting agent works from extracts, not raw sources. Keep the extracts beside the contract document as evidence.

Done when every source from step 1 belongs to exactly one extract and every extract has all its sections.

### 5. Draft the contracts

Write the product requirements as system contracts (see layers.md): glossary first, features grouped by capability, globally numbered requirements with testable consequences. Where code and documents disagree, state current code behavior as intent and tag it as an assumption; behavior that cannot be intended (broken or unsafe) becomes a recorded gap, not a requirement. Cite companion documents instead of restating them. In the addendum, map every legacy functional requirement ID to its new requirement (cross-cutting non-functional requirements are implied and need no complete crosswalk; map one only when it carries a legacy source worth keeping), record deployed technical choices, and list gaps, each linked to the requirements it affects.

Done when every legacy functional ID is mapped or listed as not carried, and every assumption appears in the assumptions index.

### 6. Review with the owner

Present the three questions that block later layers; default the rest. Merge the owner's own edits to the draft before applying answers. Then audit the glossary: every domain noun used is defined; no two entries overlap; no synonym of a defined term appears; no term collides with a UI label used for something else. Resolve each open question into a requirement, a non-goal, a gap or an explicit deferral.

Done when no open question lacks a decision or deferral and the glossary audit finds nothing.

### 7. Write the root constitution

Draft principles (P), non-negotiable constraints (H, each tied to a principle) and priority rules (R, each deciding a conflict between two principles), plus a decision record and revision authority. Principles state values; each says what it owns and what it does not own, so mechanisms and AI behavior stay in lower layers. Draw candidates from the owner's decisions so far — each past trade-off is a priority rule. Then test bottom-up: map every requirement to principles; a requirement with no fit, or a principle too narrow for what maps to it, means a principle is missing or needs widening — propose it to the owner.

Done when the owner has approved every P, H and R, and every requirement maps to at least one of them.

### 8. Ground and restructure the contracts

Organize the contracts as a shared platform part plus one part per module, keeping requirement numbers when moving them. Replace AI-behavior detail with boundary requirements (inputs, output shape, audience, gates, failure handling, pointer to the behavior spec), and add a table of AI jobs naming each job's specification, evaluation and constitution; a job missing any of them is a recorded gap. Add a grounding line to every requirement. Then run the coverage check as a script over the grounding lines, not by eye: it lists ungrounded requirements and principles, constraints or rules that no requirement cites. A rule realized only inside a child constitution is cited on that job's boundary requirement. Propose parent links for existing child constitutions; apply them only with the owner's approval. Fix section references in companion documents after renumbering.

Before calling the contracts final, run a **blind inference test**: give one or two agents only the contracts and the root constitution, with no code, addendum or lower layers, and ask them the behavior questions the reviewers marked "silent" or "conflicting" (what happens to a pending item when a setting changes, when a pause is on, when a request is rejected). A question they answer differently, or answer "undetermined", shows a rule the contracts are missing: add it as one observable line, and keep the mechanism for the architecture spine. Ask each reviewer to say, for every finding, whether the layers above could already settle it.

Done when the coverage script reports no ungrounded requirement and no uncited principle, constraint or rule, and the blind readers agree on every question asked.

### 9. Record the architecture spine

Record the cross-cutting decisions that keep modules compatible: shared state and its owner, the state machines, identity, routing, contracts between modules, environments. Write them in terms of roles, not names, and keep the stack, versions, project ids, structure, module lists and diagrams of the current code in a seed companion that is refreshed with the code (layers.md rule 7). Sweep the code with parallel read-only readers, one per concern (state machine, client, server and data), each writing an evidence file with file and line references, and check any claim the readers disagree on yourself. Tag each decision **adopted** (the code already follows it), **target** (new work must follow it; the code does not fully meet it yet) or **assumption** (the code's behavior, not yet an owner decision). Do not write gaps into the spine; the differences from the code go into the contracts' addendum. Then run four independent reviews: a rubric review, an adversarial review (two features that both follow every decision yet clash), a version check, and a reconcile against the contracts.

Reviews of the spine may still find defects in the contracts above it (a rule the contracts never state, or two that conflict). Fix those in the contracts, not the spine, and keep requirement decisions in a separate list from architecture decisions when you put them to the owner. If this happens often, the contracts were finalized too early: run the blind test of step 8 before calling them final.

Done when the spine is final and every rule the code does not yet meet is tagged as a target with its difference recorded in the contracts' addendum.

### 10. Build the baseline initiative

Create one baseline initiative whose epics are the product's capabilities. Each epic lists its invariants as requirement lines citing the contracts, each linked to the tests or evaluations that guard it, with touch points to other epics. Do not create stories for built work. Pilot one epic with the owner before writing the rest.

Carry every testable consequence of each upstream requirement into the epic, not only its headline: the first pilot draft dropped two whole requirements and many consequences. Find the guard for each invariant with a reader that checks test bodies, and rate it guarded, partial or unguarded; record partial and unguarded as test debt in the epic's own addendum (`addendum.md` beside the epic), not in the epic and not in the contracts' addendum, which keeps only gaps where behavior differs from the contracts. Then audit the epic against its upstream (initiative requirement, contracts, root constitution, spine) by calling the `review-with-multi-debate` skill, with the claim "the epic's invariants match their upstream exactly: nothing dropped, nothing added, ids correct, constraints verbatim, no volatile facts". Fix what it finds and run it again until it converges.

A guard is a named check (a file and a case) that runs, fails when its clause breaks, and runs the part of the system that owns that clause; it may mock everything else. The owner of a clause is the role the cited spine decision names. A label on the guard line cannot show this; only reading the test can. So audit the guards against the code with a second call to `review-with-multi-debate`, with the claim "each guard runs the role that owns its clause, as named by the cited spine decision, does not mock that role, and asserts the requirement rather than the code's current behavior". Then sort each failing guard against the root constitution's stage principle (here P6, quick implementation without immediate harm) with a third call: needed now when its clause's failure causes immediate harm or breaks a root constraint, deferrable otherwise. Record both lists in the epic's addendum, each row linked to its epic rule. A deferrable guard whose contract states the rule as mandatory becomes an open question in the contracts' addendum, grouped by policy rather than one per requirement; the rule stands until the owner answers.

Done when every epic, not only the pilot, has a converged upstream audit and a converged guard audit, each newer than the last edit to the epic and to the upstream requirements it cites, and every failing guard is sorted in the epic's addendum.

### 11. Turn gaps into work (planned)

Classify every gap as to fix, to remove, to verify, test or document debt, or not a gap (accepted or withdrawn). Turn the first three into backlog tickets.

### 12. Consolidate and retire (planned)

Apply the retain, consolidate, reference, archive or replace decision to every old document; retire superseded tracking systems; point agent instruction files at the new structure.

## Steady state

A change flows downward: root constitution, then contracts or child constitutions, then epics, then code. Reviewers' requests go to the layer they concern. New work names the baseline epics it touches before it is built.

**A requirement change.** Review a change by where it lands and by its footprint, not by re-auditing everything:

1. Place it: find the highest layer it truly belongs to with the altitude test below; a request worded as a contract tweak may be a root value, or the reverse.
2. Record the owner's decision, with its date, in that layer's decision record or the memlog before editing anything.
3. Map the footprint: down, every citation of the changed ids (this list is the review scope); sideways, overlaps and conflicts in the same layer; up, whether the change still fits its parent's principles.
4. Edit top-down, one layer at a time; rewrite each layer only from the one above it, never from the original request.
5. Review each changed layer, scoped to the change: fidelity of changed items and of the items that cite them; altitude, provenance and no volatile facts for new text; for each changed epic invariant, whether its guard still asserts the new rule. Earlier audit results stay valid only where neither the item nor anything it cites changed.
6. If the code already behaves this way, update the invariants. If the change is approved but not built, keep the invariants and add a planned-change row to the epic addendum. If the code now disagrees, record a gap for step 11.
7. Log the passed audits in the memlog and commit.

A gap the change now allows is settled by the spec change, not by code; say so in the addendum.

**Altitude and provenance.** Fidelity checks cannot catch a rule placed too high or one nobody decided; every later audit copies it faithfully downward. Whenever text is added or reworded, check it against the owns / does-not-own table and rule 6 in `references/layers.md`: an item that names a mechanism, or serves one feature, moves down a layer; an item with no owner decision is flagged for the owner to confirm or drop.

**Bottom-up collisions.** When a downstream decision collides with the letter of an upstream rule, review that rule's altitude before bending the downstream document; otherwise lower layers quietly work around an over-strict root.

**A code merge.** After merging the product's main branch into the docs branch:

1. List the code commits since the last merge and read each diff; skip test tooling and pure refactors unless a guard cites the file.
2. For each behavior change, find the requirement that owns it; add the new behavior as a testable consequence, then reword the epic invariant to match.
3. Check that every guard the epics cite still exists by its case name; tests are often renamed in the same change. Re-point renamed guards, and update the epic addendum's test-debt row when the change adds the missing case (marked not yet re-audited).
4. Refresh the seed companion for new or renamed names; change the spine only when a cross-cutting rule moved.
5. Check the trace upward: a contract requirement added on another branch must be cited by its initiative requirement.
6. Check which gaps the merge closed, and record new evidence (release records, attack runs) in the contracts' addendum.
7. Log the update in the memlog and commit it apart from the merge commit.

Doc edits landed by other branches follow the same rules: status written into an epic ("planned, not yet built") belongs in its addendum.
