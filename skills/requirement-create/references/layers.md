# Layers, artifacts and lineage rules

Intent: define the target requirement structure, what each layer owns, how layers cite each other, and how each kind of requirement is verified. This is the template a project's rules file starts from; once the project has its own rules file, that file wins.

## The layers

```
Root constitution (P / C / R, decision record)          human-approved
 ├─ Contracts: product requirements (FR / NFR)          verified by code tests
 │     each requirement: "Grounding: P2, C1"
 │     boundary requirement per AI job ───────────┐
 ├─ Content constitution (child P / C / R)         │    human-approved
 │     each child principle: "Parent: P1"          │
 │     └─ content inventories and authoring specs  │    verified by content review
 └─ AI behavior constitutions (child P / C / R)    │    human-approved
        each child principle: "Parent: P1"         │
        └─ AI behavior specifications ◄────────────┘    verified by evaluations
              each requirement grounded in the child constitution
Architecture spine: cross-module decisions, read from code
Baseline initiative → capability epics → invariant lines → tests / evaluations
Gaps → hand-off to implementation work (outside these skills)
```

A project uses only the branches it has; a content branch exists only where the product ships authored learning or domain content whose quality is judged by review rather than by tests.

| Layer | Owns | Does not own |
| --- | --- | --- |
| Root constitution | Values that survive any redesign; non-negotiable constraints, only where breaking one causes systematic or immediate, uncontrolled harm; priorities between values | How any value is realized (mechanism words such as server, browser, table); one feature's rules |
| Contracts | Deterministic system behavior a user or operator can observe: who can do what, state transitions, routing, data, gates, failure handling | Quality of AI output or of authored content; how it is built or where data is stored |
| Content constitution | Values for authored content, narrowing root principles, whoever the author is (human or AI) | System behavior; conflicts between root principles |
| Content inventories and specifications | Which content exists and the rules one item must meet | Values; system mechanics |
| AI behavior constitution | Values for one AI job, narrowing root principles | Conflicts between root principles |
| AI behavior specification | Observable quality of AI output | System mechanics |
| Architecture spine | Decisions several modules must share | Product intent |
| Epics | Invariants of one capability, with touch points to others | Values; behavior quality |

## Rules

1. **One verification method per requirement.** A requirement checked by code tests belongs to the contracts; one checked by evaluation belongs to an AI behavior specification; one checked by content review belongs to the content branch. A requirement that mixes them is split at the seam: the system guarantees structure and gates, the model or the author is judged on content.
2. **Boundary requirements** are the only place the contracts mention an AI job: its inputs, output shape, audience, gates, failure handling, and a pointer to the behavior specification and its evaluation suite. They let a future change that alters an AI job's inputs or audience be caught as a conflict.
3. **Parents narrow, never contradict.** A child principle names its parent. A conflict between two root principles is decided only in the root.
4. **Every requirement is grounded; every principle is realized.** Check both directions after any change to either layer.
5. **An AI job without a behavior specification is a recorded gap** and falls directly under the root until one exists.
6. **Constitutions are written only by owner decision; lower layers by owner decision or recorded inference.** Every principle, constraint and priority rule, in the root or a child constitution, traces to a decision-record row. A contract requirement, spine decision or epic invariant traces to a decision-record row or open-question id, or is an inference the layers above already settle, tagged `[ASSUMPTION]` with its reasoning and listed in the assumptions index until the owner confirms it. "It was in the draft" is neither. Passing tests or evaluations never changes any of them.
7. **Volatile facts live in the more concrete file; links point from concrete to abstract.** The more abstract and stable a file, the fewer things it may hold that change often: gaps, temporary restrictions, accepted limitations, deployed technical choices, status. These go in a more concrete companion (the addendum), which links up to the requirements they affect. The stable file never links down to them, so it does not change when a gap is found or closed. This holds for every pair of layers, not only the PRD and its addendum. The architecture spine is upstream of the code and the epics: it states rules and roles ("the progress writer", "the room's owner record"), not function names, file names, versions, project ids, module lists or diagrams of the current structure. Those go in a refreshable seed companion that follows the code, and the module-to-module interactions go in the epics' touch points.
8. **One source of requirements.** Once a project has a hierarchy, no requirement lives outside it. Work documents (plans, specs for one change, stories) may cite requirement ids but never state a requirement of their own.
9. **Each document carries its own governance.** Every hierarchy document opens with a header copied from its row in the project's rules file (see [templates.md](templates.md)), so an editing agent sees the layer's scope and change authority without opening another file.

## Identity and citation

- Number requirements globally and keep the numbers stable. Withdraw a requirement by marking it withdrawn in place; do not renumber.
- Cite legacy IDs with their source when numbers collide across documents (`spec-102 FR-013`, `cb-request R4`).
- Keep archived sources at stable paths while anything cites them.
- Gap IDs are stable too; mark gaps accepted or withdrawn rather than deleting them.

## Contract document shape

Glossary first; every later section uses its terms verbatim. Features grouped by capability, shared platform before per-module parts. Each requirement: actor, capability, conditions; testable consequences; grounding line. Cross-cutting non-functional requirements; non-goals; scope; open questions and decisions; assumptions index. An addendum holds the legacy crosswalk, deployed technical choices, and the gap list.

## Root constitution shape

Scope and layering; principles table (ID, principle, owns, does not own); constraints table (ID, principle, constraint); priority-rule table (ID, conflict, rule, when decided); children table (child, constitution, specifications, status); decision record. Its revision authority is its row in the project's rules file, shown in its header.
