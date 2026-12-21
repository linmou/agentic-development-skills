---
name: requirement-lineage
description: DRAFT — Import an existing project's scattered requirements, code and tests into one traceable requirement hierarchy, from a root constitution down to contracts, AI behavior specs, epics and evidence, then hand it to requirement-create.
disable-model-invocation: true
metadata:
  requires: requirement-create@^0.2.0, review-with-multi-debate@^1.0.0
---

# Requirement lineage

Intent: turn a brownfield project's fragmented requirement documents into one system in which every requirement has a **lineage** — up to a human-approved root of principles, down to the code or evaluation that verifies it — so new work can be checked against old work before it changes shared behavior. This skill runs once per repository: it induces the hierarchy from the whole body of evidence, which placing requirements one at a time cannot do, because the root would then depend on their order. Afterwards every change goes through the `requirement-create` skill, and this skill never runs on the repository again.

Status: **draft**, distilled from the first run (PhishingTrainingProgram, 2026-10-22); step 11 is designed but not yet run. Turning gaps into work is out of scope; the gap list is the hand-off. Record each revision in [references/draft-log.md](references/draft-log.md).

A run's progress belongs to the project, never to this skill. Record each step's completion as an event in the project's decision log, with the evidence for its "Done when". Before starting a step, check every earlier step's "Done when" against the repository, not against the log or memory; a later edit can undo an earlier step. The current step is the first one whose "Done when" fails, never a stored status. When a later change breaks an earlier step (a root change mid-run, a contract defect found while writing the spine), go back to that step, redo it only for the affected items, then come forward again.

The target structure — layers, artifacts, ID and citation rules — is in `requirement-create`'s [references/layers.md](../requirement-create/references/layers.md), and the rules file and document header in its [references/templates.md](../requirement-create/references/templates.md). Read both before step 5.

Ground rules for every step:

- The **owner** decides values, priorities and scope; the agent proposes candidates drawn from evidence and the owner's own decisions.
- Code and live systems are the evidence for current behavior; documents are claims to be checked.
- Edit only the artifacts the owner named in the current request. Report everything else as a proposal.
- Ask the owner in plain, everyday language, a few blocking questions at a time; offer "keep current behavior, revisit later" for the rest.
- Before answering an owner's question about behavior, check it in the code.
- Each artifact traces only the layer directly above and the layer directly below it, with full file paths. The root lists child constitutions, not their specifications; a contract lists the next layer down it hands off to.
- Put volatile facts (gaps, temporary restrictions, technical choices, status) in the more concrete file, linked up to the requirement; never write them into a more abstract file, and never link down from it (layers.md rule 7).
- Log every owner decision, with its date and reason, in the decision log of the artifact it changes.
- Create the project's rules file with the first hierarchy document (step 5), add a row whenever a new layer gets its first document, and give every hierarchy document its header when it is written.
- Once the root constitution is approved (step 7), place each later owner correction with `requirement-create`, not by hand. Log each returned `change_id` in the current step's event. A response with status `ended` closes its changes; `needs_owner` or `error` means at least one still waits or failed. The step waits until every change it sent has ended, handling each change's own status: on `placed`, add its new assumptions to the next owner review; on `deferred`, add its open question to that review; on `withdrawn`, record why in the row that asked for it; on `needs_owner`, collect its questions with those of the other waiting changes and put them to the owner together, then call `requirement-create` again for each such change with its `change_id` and the owner's answer as `owner_decision`; on `error`, stop the step, report, and re-enter it once the cause is fixed. When all have ended, re-read the documents they changed before continuing the step.

## Steps

### 1. Survey

Inventory every requirement-bearing source: specs, plans, design notes, agent instruction files, feature files and tests, records, and git history. Classify each as **intent**, **observed behavior**, **evidence**, **process**, or **stale**. Follow every claim of authority ("normative", "source of truth", "ledger") to its target and check that the target is under version control. Record installed tool versions against the latest upstream. List disputed facts that only the live system can settle, and settle them with read-only queries. Also list the **producers**: skills, templates, tools or agent instructions that write requirement-bearing documents, found by reading what produced each source, not by matching names. Write the inventory (path, class, producer) to a file beside the future hierarchy; step 11 turns it into the retirement ledger.

Done when the inventory file lists every source with one class and its producer, every authority claim resolves to a tracked file or is flagged, and every disputed fact is settled or listed as unverified.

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

Draft principles (P), non-negotiable constraints (C, each tied to a principle) and priority rules (R, each deciding a conflict between two principles), plus a decision record and revision authority. Principles state values; each says what it owns and what it does not own, so mechanisms and AI behavior stay in lower layers. Draw candidates from the owner's decisions so far — each past trade-off is a priority rule. Then test bottom-up: map every requirement to principles; a requirement with no fit, or a principle too narrow for what maps to it, means a principle is missing or needs widening — propose it to the owner.

Done when the owner has approved every P, C and R, and every requirement maps to at least one of them.

### 8. Ground and restructure the contracts

Organize the contracts as a shared platform part plus one part per module, keeping requirement numbers when moving them. Replace AI-behavior detail with boundary requirements (inputs, output shape, audience, gates, failure handling, pointer to the behavior spec), and add a table of AI jobs naming each job's specification, evaluation and constitution; a job missing any of them is a recorded gap. Add a grounding line to every requirement. Then run the coverage check over the grounding lines, not by eye: `check_grounding.py` (copied from `requirement-create` into the project, its arguments recorded in the rules file's Checks section) lists ungrounded requirements and principles, constraints or rules that no requirement cites. A rule realized only inside a child constitution is cited on that job's boundary requirement. Propose parent links for existing child constitutions; apply them only with the owner's approval. Fix section references in companion documents after renumbering.

Before calling the contracts final, run a **blind inference test**: give one or two agents only the contracts and the root constitution, with no code, addendum or lower layers, and ask them the behavior questions the reviewers marked "silent" or "conflicting" (what happens to a pending item when a setting changes, when a pause is on, when a request is rejected). A question they answer differently, or answer "undetermined", shows a rule the contracts are missing: add it as one observable line, and keep the mechanism for the architecture spine. Ask each reviewer to say, for every finding, whether the layers above could already settle it.

Done when the coverage script reports no ungrounded requirement and no uncited principle, constraint or rule, and the blind readers agree on every question asked.

### 9. Record the architecture spine

Record the cross-cutting decisions that keep modules compatible: shared state and its owner, the state machines, identity, routing, contracts between modules, environments. Write them in terms of roles, not names, and keep the stack, versions, project ids, structure, module lists and diagrams of the current code in a seed companion that is refreshed with the code (layers.md rule 7). Sweep the code with parallel read-only readers, one per concern (state machine, client, server and data), each writing an evidence file with file and line references, and check any claim the readers disagree on yourself. Tag each decision **adopted** (the code already follows it), **target** (new work must follow it; the code does not fully meet it yet) or **assumption** (the code's behavior, not yet an owner decision). Do not write gaps into the spine; the differences from the code go into the contracts' addendum. Then run four independent reviews: a rubric review, an adversarial review (two features that both follow every decision yet clash), a version check, and a reconcile against the contracts.

Reviews of the spine may still find defects in the contracts above it (a rule the contracts never state, or two that conflict). Fix those in the contracts, not the spine, and keep requirement decisions in a separate list from architecture decisions when you put them to the owner. If this happens often, the contracts were finalized too early: run the blind test of step 8 before calling them final.

Done when the spine is final and every rule the code does not yet meet is tagged as a target with its difference recorded in the contracts' addendum.

### 10. Build the baseline initiative

Create one baseline initiative whose epics are the product's capabilities. Each epic lists its invariants as requirement lines citing the contracts, each linked to the tests or evaluations that guard it, with touch points to other epics. Do not create stories for built work. Pilot one epic with the owner before writing the rest.

Carry every testable consequence of each upstream requirement into the epic, not only its headline: the first pilot draft dropped two whole requirements and many consequences. Find the guard for each invariant with a reader that checks test bodies, and rate it guarded, partial or unguarded; record partial and unguarded as test debt in the epic's own addendum (`addendum.md` beside the epic), not in the epic and not in the contracts' addendum, which keeps only gaps where behavior differs from the contracts. Then audit the epic against its upstream (initiative requirement, contracts, root constitution, spine) by calling the `review-with-multi-debate` skill, with the claim "the epic's invariants match their upstream exactly: nothing dropped, nothing added, ids correct, constraints verbatim, no volatile facts". Fix what it finds and run it again until it converges; an `unresolved` or `error` result stops that epic and goes to the owner with the disputed criteria.

A guard is a named check (a file and a case) that runs, fails when its clause breaks, and runs the part of the system that owns that clause; it may mock everything else. The owner of a clause is the role the cited spine decision names. A label on the guard line cannot show this; only reading the test can. So audit the guards against the code with a second call to `review-with-multi-debate`, with the claim "each guard runs the role that owns its clause, as named by the cited spine decision, does not mock that role, and asserts the requirement rather than the code's current behavior". Then sort each failing guard against the root constitution's stage principle (the principle that sets how much the current stage of the product must guarantee; in the first run, P6, quick implementation without immediate harm) with a third call: needed now when its clause's failure causes immediate harm or breaks a root constraint, deferrable otherwise. Record both lists in the epic's addendum, each row linked to its epic rule. A deferrable guard whose contract states the rule as mandatory becomes an open question in the contracts' addendum, grouped by policy rather than one per requirement; the rule stands until the owner answers.

Done when every epic, not only the pilot, has a converged upstream audit and a converged guard audit, each newer than the last edit to the epic and to the upstream requirements it cites, and every failing guard is sorted in the epic's addendum.

### 11. Consolidate and retire (planned)

Run this right after step 10; it does not wait for code. An old document can retire once each item in it has a home in the hierarchy (a requirement, a gap, an assumption or a planned-change row); unbuilt behavior is already a gap. Turning gaps into work belongs to other skills; the contracts' addendum is the hand-off.

Turn the step-1 inventory into the retirement ledger: first re-survey the repository for requirement-bearing documents added since step 1 and add them; then give each row its decision (retain, consolidate, reference, archive or replace) and its retirement condition, either "now" or a condition the repository can show (a gap id closed, a file present), never a date or a memory. A source that still states requirements of its own is absorbed with `requirement-create` and left citing the ids, or retired. Apply every "now" row: move archived files with history-preserving moves, leave a "superseded by" pointer in replaced ones, and fix the links. Move the open items of any old tracking system into the gap list, then retire it. For every producer in the inventory that would keep writing requirements outside the hierarchy, remind the owner to decide: deprecate it, change it to write into the hierarchy or cite ids, or keep it with a reason; record the decision in the rules file and never edit the producer yourself. Point agent instruction files at the rules file, with its rule that no requirement lives outside the hierarchy. Log the ledger in the decision log. A later session resumes by checking earlier steps' "Done when" and then rereading the ledger's conditional rows; if a reminder is wanted, one issue that points at the ledger, holding no status of its own.

Done when every source has a ledger row, every "now" row is applied, every conditional row names a condition the repository can show, every producer has a recorded owner decision, no tracked file outside the hierarchy claims authority over requirements or product behavior, the project's header and grounding checks pass, and every moved link resolves.

## Hand-off

After step 11 the hierarchy is maintained only by `requirement-create`: every requirement change, every absorbed document and every code merge goes through it, governed by the project's rules file. The contracts' addendum hands the gap list to whatever turns gaps into work.
