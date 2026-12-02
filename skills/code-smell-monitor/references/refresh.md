# Refresh a child skill

Intent: keep an existing child current with the least rewriting — re-examine only what changed, and never touch what people own.

`$CSM` below is this skill's directory; `<child>` is the child skill directory.

1. **Measure.** `python3 $CSM/scripts/child_skill.py stale --repo . --child <child>`. `fresh` → stop; nothing to refresh. `incompatible` → the upstream contract left the child's `requires` range; regenerate after reading the upstream `contract.json` `changes`.
2. **Recover the spec.** `python3 $CSM/scripts/child_skill.py spec --repo . --child <child> > <scratch>/spec.json`.
3. **Re-examine affected blocks only.** For each entry in `affected_blocks`, `changed_inputs`, `structure_changes` and `missing_scope_paths`, re-read that input and update the matching spec section: new or removed package roots and scopes (`packages`), analyzer configs (`analyzers`), rule evidence (`rules`), governing sources whose wording, status or supersession changed (`constraints`), query-API sources (`data-access`), detector files (`detectors`), and the gaps those changes open or close (`coverage`). Leave unaffected sections exactly as recorded.
4. **Respect ownership.** `hand_edited_blocks` lists managed blocks someone edited. Move the human content into *Manual rules* or *Justified exceptions* (or text outside markers) before rendering; pass `--overwrite-edited ID` only when the edit is already preserved elsewhere. Never edit manual sections during refresh; report an exception that now points at removed code as a stale exception instead of deleting it.
5. **Render and validate.** `render --repo . --spec <scratch>/spec.json`, then `validate`. `render` rewrites only managed blocks and writes nothing when the output is unchanged.
6. **Confirm.** `stale` now reports `fresh`.

**Done when** `stale` is `fresh`, `validate` passes, and the diff touches only managed blocks tied to the reported changes plus `provenance.json`.
