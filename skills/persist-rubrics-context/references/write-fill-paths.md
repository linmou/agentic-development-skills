# Write fill paths

Intent: name the source of every stored attribute, so no memory file is written with a guessed or missing field. Internal to this skill; callers need only `../contract.json`.

Every attribute required by the storage templates and `validate_rubric_memory.py` must be filled before a write.
Sources (only these): `seed` Request · `inference` from `human_feedback` (+ disk where noted) · `construct` (`rubric-construction` Response) · `ask` (interactive) · `fail` (error, no write).

## All entries

| Stored attribute | Source | Rule |
|------------------|--------|------|
| `id` | inference | Stable id from content slug (`CTX-…` / `RUB-…`); merge keeps existing id |
| `lifecycle` | inference | Object; `sunset_condition` string (may be `""`) |
| Domain folder path | inference | From content topic keywords (e.g. workflow, writing); not a Request field |

## Context branch (`contexts/**/*.json`)

| Stored attribute | Source | Rule |
|------------------|--------|------|
| `statement` | inference | One concrete reusable claim from `human_feedback` |
| `intent_keywords` | seed → inference | See **Intent rule** |
| `context_keywords` | inference | Short situation tags from the claim (what world/state the fact is about), not goals |
| `scope.include` | inference | Where the fact applies (non-empty list) |
| `scope.exclude` | inference | Where it does not apply (non-empty list) |

## Rubric branch (`rubrics/**/*.json` + index row)

The entry body is built by skill `rubric-construction`, under its `contract.json` (`^2.0.0`), in a subagent or by invoking the skill. Send one Request per rubric candidate, written out first as a `skill-request` block:

| Request field | Value |
|---------------|-------|
| `criteria` | the candidate's reusable part of `human_feedback` |
| `intents` | **Intent rule** goals |
| `context_refs` | **Situation rule** facts |
| `entry` | the existing file, on merge only |
| `set` | active rubrics in the same domain folder, minus the merge target |
| `aggregation` | `"reported separately"` |

Handle its `status`:

| `status` | Action |
|----------|--------|
| `ok` | Judge `entry` + `check` with `rubric-persistence-rubric.md`; a `check.verdict` other than `pass` is proposed as `skip` |
| `needs_input` naming a sibling to merge | Propose `merge` into that sibling; if decided, rebuild with it as `entry` |
| `needs_input`, any other gap | Ask for the items in `missing` (interactive), else `status=error`; no write |
| `error` | `status=error` with its `errors` copied; no write, and no resend of the same Request |

| Stored attribute | Source | Rule |
|------------------|--------|------|
| `id`, `title`, `applicability.*`, `dependencies.*`, `decision_rule.*`, `lifecycle` | construct | Response `entry`, written unchanged |
| `intent_keywords` (index) | seed → inference | **Intent rule** |
| `context_keywords` (index) | inference | Situation tags for index routing |
| `applicability_summary` (index) | inference | One-line summary of `entry.applicability` |
| `path` / `status` (index) | inference | Path under domain; `status=active` on append |

## Intent rule (seed → inference)

1. If Request `intents` non-empty → primary seeds.
2. Else → infer goals from `human_feedback` (purpose served, not criterion text).
3. **Generalize** to durable goals (reusable across runs). Reject sole use of one-off titles ("Finish B1 today").
4. `intent_refs` = goal sentence(s); `intent_keywords` = short tokens from those goals + feedback.

## Situation rule (for `context_refs` / merge / non-overlap)

Precedence:

1. Claim in `human_feedback` (and derived `statement`)
2. Existing disk contexts under `project_root`
3. Infer remaining situation tags / domain from content

## Validation fail-closed

After any rubric write (and recommended after a context write) run `scripts/validate_rubric_memory.py`. If it fails, do not leave index and file inconsistent: repair, or report `validation.ok=false` with `status=error`. A missing attribute from the tables above is a construction bug: infer again or fail.
