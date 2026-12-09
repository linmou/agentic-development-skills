# Reading project memory

Intent: let an agent use the saved contexts and rubrics from this repository without the original conversation or installed authoring skills.

## Find applicable memory

Paths in this guide are relative to `.co-improvement/learnt/`. Paths stored in `rubrics/index.json` are relative to the project root.

1. Read every JSON file under `contexts/`, when present. Apply each statement within its `scope.include` / `scope.exclude` and check its retirement condition.
2. Read `rubrics/index.json`, when present. Select active entries relevant to the task using their keywords and `applicability_summary`, then open the files at their `path` values.
3. Check each rubric's `applicability.include` / `applicability.exclude` and `dependencies` before scoring. Report an excluded case as not applicable. The entry file contains the scoring rules; the index only helps find it.

## Understand the JSON fields

| Field | Meaning |
|---|---|
| `id`, `title` | Stable identifier and the quality a rubric measures. Contexts use `id` and `statement`. |
| `statement`, `scope` | A saved fact or constraint and the situations where it applies. |
| `intent_keywords`, `context_keywords` | Search terms for goals and situations; these are not scoring rules. |
| `applicability` | Cases included in or excluded from a rubric. |
| `dependencies.intent_refs`, `dependencies.context_refs` | Goals and contextual assumptions that justify the rubric. These can be natural-language statements, not necessarily file paths. |
| `decision_rule.score_X_rule` | The condition for anchor score X. |
| `decision_rule.score_X_support_examples` | Examples that satisfy the rule for score X. |
| `decision_rule.score_X_counter_examples` | Pairs showing the neighboring scores above and below X, explained below. |
| `decision_rule.fail_fast` | Optional condition that makes ordinary scoring inappropriate; report it explicitly if triggered. |
| `lifecycle.sunset_condition` | When the memory should stop applying. An empty string specifies no retirement condition. |

## Read scores and counterexamples

On the usual 1–5 scale, 5 is the highest quality. Rules define anchors 5, 3 and 1; counterexamples explain the intermediate scores 4 and 2. Use the scale stated in the entry if it differs.

Each `score_X_counter_examples` value is a list of pairs in this order: `[[higher_example, lower_example], ...]`. Older entries may label them `counter+` and `counter-` or simply `+` and `-`.

| Anchor X | First item: higher adjacent score (`+`) | Second item: lower adjacent score (`-`) |
|---|---|---|
| 5 | N/A: already the maximum | 4 |
| 3 | 4 | 2 |
| 1 | 2 | N/A: already the minimum |

The signs indicate direction from the anchor. A counterexample shows why a nearby case receives a different score; it is not automatically a bad example. `N/A` in a pair marks a scale boundary, not an unscorable artifact.

For example, if a rubric scores completeness of four required fields, anchors could be 5 = all four present, 3 = exactly two present, 1 = none present. Its score-3 pair could be:

```json
[
    "Higher adjacent score: 4. Three of four required fields are present; one more than the score-3 support example, but one short of score 5.",
    "Lower adjacent score: 2. One of four required fields is present; one fewer than the score-3 support example, but one more than score 1."
]
```

## Apply a rubric

Identify the evidence in the artifact, match it to a rule or an explained intermediate boundary, and report the rubric id, score and a short evidence-based reason. Report different rubrics separately unless the task specifies how to combine them.

If rules and examples assign different scores to the same case, or a boundary is insufficiently defined, report the ambiguity and the conflicting fields instead of guessing. Missing or malformed referenced files are gaps to report. A JSON validator checks structure, not whether examples deserve their claimed scores.

## Maintain the files

Use `persist-rubrics-context` for approved context and rubric changes; it delegates rubric construction and checks to `rubric-construction`. Keep facts and criteria in their JSON entries and route rubric files through the index. This guide explains the format and does not override an entry's project-specific meaning.
