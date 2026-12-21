---
name: requirement-create
description: Create, change or remove a requirement in a project's requirement hierarchy (constitution, contracts, architecture spine, epics, AI or content specifications) by placing one decision at its proper layer, grounded upward and checked for conflicts. Also starts a hierarchy from nothing, and keeps it in step after a code merge. Use when adding a feature requirement, changing or withdrawing a rule, answering "where does this requirement belong", or after merging product code into a repository that has a requirement hierarchy.
---

# Requirement create

Intent: keep one source of requirements in a repository. Every new or changed requirement is placed once, at the layer it truly belongs to, grounded in the layers above it, and checked against what already depends on it, so new work cannot quietly contradict old work.

The atom of this skill is **placing one decision**. A change or a removal is the same atom applied to an existing item. A hierarchy built from nothing is this atom repeated, top-down. A brownfield repository with scattered requirements is imported in bulk by the `requirement-lineage` skill first, which then hands over to this one.

## Governance comes from the project

The project's rules file governs: its layers, which documents hold them, what each owns, who may change it, how changes are recorded and checked. Every hierarchy document carries a header copied from its row. Read the rules file and the header of every document you touch before editing; they win over this skill's references.

If the repository has no rules file, create one from [references/templates.md](references/templates.md) and [references/layers.md](references/layers.md), with the owner choosing where the hierarchy lives and which branches exist, and point the agent instruction files at it. Copy `scripts/check_headers.py` and `scripts/check_grounding.py` into the project beside the rules file; each records its own version. When a project copy is older than the one in this skill, say so in the report and offer to refresh it; never refresh silently.

## Ground rules

- The **owner** decides values, priorities and scope. Constitution items (principles, constraints, priority rules, root or child) are written only by an owner decision. A lower-layer item may also be an inference the layers above already settle (layers.md rule 6).
- Code and live systems are the evidence for current behavior; documents are claims. Check behavior in the code before answering an owner's question about it.
- Ask in plain, everyday language, a few blocking questions at a time.
- Edit top-down, one layer at a time, and rewrite each layer only from the one above it, never from the original request.
- Never edit, disable or deprecate another skill or tool; remind the owner and record their decision.

## Placing one decision

Steps move forward, but a later finding may send a change back to an earlier step; the decision entry then gains a dated line saying why. A change ends `placed`, `deferred`, `withdrawn` or `error`, and an ended change is never reopened: a later divergence is a new change.

0. **Split.** A request may hold several decisions (a new contract requirement, a spine rule, a priority rule). Make one change per decision and run the steps below for each.

1. **Look for the same requirement elsewhere.** Read the hierarchy for items that already state, overlap or contradict the request. Then look outside it: work documents and recently added files near the affected code that state the same requirement on their own. For each such document, propose absorbing its requirement here and leaving the document to cite the id. When a document was written by another skill, template or tool that keeps producing requirements outside the hierarchy, remind the owner to decide: deprecate the producer, change it to write here or cite ids, or keep it with a reason. Record the decision in the rules file's decision record. A producer reminder never blocks this change.

2. **Place it.** Find the highest layer the request truly belongs to, using the owns / does-not-own columns of the rules file. A request worded as a contract tweak may be a root value, or the reverse. An item that names a mechanism (server, table, file) or serves one feature moves down a layer.

3. **Ground it upward.** Name the parent items it rests on. If none fits, a parent is missing: add it to this change's footprint and place it first, with this same procedure one layer up, or, with the owner, drop the item as unneeded (the change ends `withdrawn`). A missing constitution item always goes to the owner.

4. **Map the footprint.** Down: every citation of the changed ids; this list is the review scope. Sideways: overlaps and conflicts in the same layer. Up: whether the item still fits its parents. When it collides with the letter of an upstream rule, review that rule's altitude before bending the new item; otherwise lower layers quietly work around an over-strict parent. If the review shows this item is at the wrong layer, go back to step 2. The footprint may not share an id with another open change in the decision log; if it does, finish or settle that change first.

5. **Decide or ask.** Infer, without asking, only when the layers above already settle the point: another reader given only those layers would reach the same answer. Write the result tagged `[ASSUMPTION]` with its reasoning and add it to the assumptions index. Ask the owner when the item adds or changes a value or trade-off, conflicts with an upstream rule, or leaves two readings plausible; the change waits as `needs_owner`. An answer that moves the item to another layer sends it back to step 2. An owner who declines ends it `withdrawn`. When the owner has not answered and the caller must proceed, defer: keep current behavior, write it as `[ASSUMPTION]` with the question still open in the assumptions index, and end the change `deferred`. Never defer a constitution item.

6. **Record before editing.** Write the decision (or the inference), with its date and reason, in the decision record named by the document's header. The entry carries a `change_id`, the request, the decision or open question, the footprint and any `caller_tag`: the intent the repository cannot show. It never carries a progress state; progress is read from the repository (see Resume). A change that stops at `needs_owner` writes this entry with its question and nothing else.

7. **Edit.** Apply the change top-down through the footprint. A new document gets its header from the rules file and a row there. A withdrawn item is marked withdrawn in place; ids are never reused. Volatile facts (gaps, status, temporary limits, technical choices) go in the companion addendum, never in the more abstract file (layers.md rule 7). A citation found outside the footprint sends the change back to step 4.

8. **Check.** Run the project's checks from its rules file (header consistency, grounding coverage). Then review each changed layer, scoped to the footprint: fidelity of changed items and of the items that cite them; altitude, provenance and no volatile facts for new text; for each changed epic invariant, whether its guard still asserts the new rule. Earlier audit results stay valid only where neither the item nor anything it cites changed. Text at the wrong altitude, or with no owner decision behind it, sends the change back to step 2.

9. **Settle against the code.** If the code already behaves this way, update the invariants. If the change is approved but not built, keep the invariants and add a planned-change row to the epic's addendum. If the code now disagrees, record a gap in the contracts' addendum. A gap the change now allows is settled by the spec change, not by code; say so in the addendum. Turning gaps into work belongs to other skills.

10. **Report and log.** Log the passed checks in the decision log and commit; the change is `placed`. Report its `change_id`, the placed items with their layers, every new `[ASSUMPTION]` for the owner to confirm or reject, every producer reminder, and the check output.

Done when the decision is recorded, every edited document's header matches the rules file, the project's checks pass or each remaining finding is reported with a reason, and nothing outside the hierarchy states the placed requirement.

## Resume

Before handling a new request, read the decision log for changes that have not ended. A change has ended when the log holds its closing event: the step-10 log line with check output, or the dated `deferred`, `withdrawn` or `error` line; these are one-time events, not a status field that is updated. For each open change, compare its footprint with the worktree and the documents: an entry with an unanswered question is still `needs_owner` (ask again or defer); otherwise continue from the first footprint item the documents do not yet reflect. An edit that matches neither the recorded decision nor the original text is someone else's (the owner's, or another branch's): keep it and re-scope around it, never overwrite it. Finish or end an open change before starting a new one that shares its ids. A caller that names a `change_id` continues that change, with the owner's answer when it waited as `needs_owner`; an unknown or ended `change_id` is an error.

## After a code merge

After merging the product's main branch into the branch that holds the hierarchy:

1. List the code commits since the last merge and read each diff; skip test tooling and pure refactors unless a guard cites the file.
2. For each behavior change, find the requirement that owns it and place the new behavior with the procedure above; then reword the epic invariant to match.
3. Check that every guard the epics cite still exists by its case name; tests are often renamed in the same change. Re-point renamed guards, and update the epic addendum's test-debt row when the change adds the missing case (marked not yet re-audited).
4. Refresh the seed companion for new or renamed names; change the spine only when a cross-cutting rule moved.
5. Check the trace upward: a contract requirement added on another branch must be cited by its initiative requirement.
6. Review the merged files for requirement-bearing documents outside the hierarchy, and for new skills, templates or tools that produce them, as in step 1 of the procedure. Compare merged decision entries with open local ones: two open changes, from different branches, that share an id go to the owner before either proceeds.
7. Check which gaps the merge closed, and record new evidence (release records, attack runs) in the contracts' addendum.
8. Run the project's checks, log the update in the decision log and commit it apart from the merge commit.

Doc edits landed by other branches follow the same rules: status written into an epic ("planned, not yet built") belongs in its addendum.
