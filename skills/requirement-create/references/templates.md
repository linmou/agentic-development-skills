# Templates: rules file and document header

Intent: give the project one governance file for its requirement hierarchy, and every hierarchy document a header copied from it, in a shape the bundled checks can read.

## Rules file

Create it at the root of the hierarchy, for example `<hierarchy>/RULES.md`, and point the repository's agent instruction files (`AGENTS.md`, `CLAUDE.md`) at it. Fill every bracket; delete rows for branches the project does not have.

````markdown
# Requirement rules: <product>

Intent: the single governance of this repository's requirements: which documents hold them, what each layer owns, who may change it, and how changes are recorded and checked.

No requirement lives outside the documents listed below. Work documents (plans, specs for one change, stories) may cite requirement ids, never state a requirement of their own. Changes go through the `requirement-create` skill or follow this file by hand.

## Layers

| Layer | Documents | Owns | Does not own | Changed by | Verified by |
| --- | --- | --- | --- | --- | --- |
| Root constitution | `<path>` | Values that survive any redesign; non-negotiable constraints; priorities between values | Mechanisms; one feature's rules | Owner decision only | Owner review |
| Contracts | `<path>` | Observable deterministic system behavior | Values; AI output quality; how it is built | Owner decision, or inference settled by the layers above, tagged [ASSUMPTION] | Code tests |
| Contracts addendum | `<path>` | Gaps, legacy crosswalk, deployed technical choices, assumptions awaiting the owner | Requirements | Agent, from evidence | Links resolve |
| <child> constitution | `<path>` | Values for <job or content>, narrowing root principles | Conflicts between root principles | Owner decision only | Owner review |
| <child> specification | `<path>` | Observable quality of <job or content> | System mechanics | Owner decision, or inference settled by the layers above, tagged [ASSUMPTION] | Evaluations / content review |
| Architecture spine | `<path>` | Decisions several modules must share, in roles | Product intent; names, versions, structure | Owner decision, or inference settled by the layers above, tagged [ASSUMPTION] | Code review against the spine |
| Seed companion | `<path>` | Current names, stack, structure | Rules | Agent, from the code | Refreshed on merge |
| Epics | `<glob>` | Invariants of one capability, with touch points | Values; behavior quality | Owner decision, or inference settled by the layers above, tagged [ASSUMPTION] | Guard tests named per invariant |
| Epic addenda | `<glob>` | Test debt, guard findings, planned changes | Requirements | Agent, from evidence | Links resolve |

Paths in `Documents` are relative to this file; separate several with commas.

## Citation

<How each layer cites its parent, e.g. "each FR and NFR ends with **Grounding:** P#, C#, R#"; "each child principle names **Parent:** P#".>

## Checks

```sh
python3 <scripts path>/check_headers.py <this file>
python3 <scripts path>/check_grounding.py --parent <file> --define '<regex>' --child <file> --item '<regex>' --cite '<regex>'
```

## Decision record

| Date | Decision | Decided by | Effect |
| --- | --- | --- | --- |
| <date> | Rules file created. | <owner> | All layers |
````

Record here every decision about the hierarchy itself: a new layer, a changed authority, and each decision about another requirement producer in the repository (deprecated, modified to cite ids, or kept with a reason).

## Document header

Put the header right after any front matter or leading HTML comment, as one blockquote. Copy `Layer`, `Owns`, `Does not own`, `Changed by` and `Verified by` verbatim from the document's row; `check_headers.py` compares them. `Parent`, `Children` and `Recorded in` are this document's own; the paths must exist.

```markdown
> **Layer:** Contracts
> **Owns:** Observable deterministic system behavior
> **Does not own:** Values; AI output quality; how it is built
> **Changed by:** Owner decision, or inference settled by the layers above, tagged [ASSUMPTION]
> **Verified by:** Code tests
> **Parent:** ../constitution-product/constitution-product.md
> **Children:** ../tickets/
> **Recorded in:** .memlog.md
> **Authority:** ../RULES.md
```
