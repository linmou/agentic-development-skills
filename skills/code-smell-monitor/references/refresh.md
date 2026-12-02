# Refresh a child skill

Intent: keep an existing child current with the least rewriting — re-examine only what changed, and never touch what people own.

`$CSM` below is this skill's directory; `<child>` is the child skill directory.

1. **Measure.** `python3 $CSM/scripts/child_skill.py stale --repo . --child <child>`. It runs the child's freshness check and adds `update_available`: this skill's analyzers or guides differ from the child's copies. `fresh` with no update → stop; nothing to refresh. An update alone → read this skill's `contract.json` `changes`, then render to replace the copies. `modified_copies` → someone edited the child's copies; move that logic into a project-local detector before rendering, or pass `--overwrite-edited copies` once it is preserved.
2. **Recover the spec.** `python3 $CSM/scripts/child_skill.py spec --repo . --child <child> > <scratch>/spec.json`.
3. **Re-examine affected blocks only.** For each entry in `affected_blocks`, `changed_inputs`, `structure_changes` and `missing_scope_paths`, re-read that input and update the matching spec section (`structure_changes.governing_docs` lists new, removed or modified instruction and decision documents; read them before touching `constraints`): new or removed package roots, top-level source directories and scopes (`packages`), analyzer configs (`analyzers`), rule evidence (`rules`), governing sources whose wording, status or supersession changed (`constraints`), query-API sources (`data-access`), detector files (`detectors`), and the repository-specific `gaps` those changes open or close (`coverage`). Leave unaffected sections exactly as recorded.
4. **Respect ownership.** `hand_edited_blocks` lists managed blocks someone edited. Move the human content into *Manual rules* or *Justified exceptions* (or text outside markers) before rendering; pass `--overwrite-edited ID` only when the edit is already preserved elsewhere. Never edit manual sections during refresh; report an exception that now points at removed code as a stale exception instead of deleting it.
5. **Render and validate.** `render --repo . --spec <scratch>/spec.json`, then `validate`. `render` rewrites only managed blocks and the copied toolkit, removes generated files that are no longer produced (including call examples from older children), and writes nothing when the output is unchanged.
6. **Confirm.** `stale` now reports `fresh` with no `update_available`, and the child's own freshness command (in its *Toolkit*) agrees.

**Done when** `stale` is `fresh`, `validate` passes, and the diff touches only managed blocks tied to the reported changes plus `provenance.json`.
