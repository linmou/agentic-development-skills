# Bootstrap a child skill

Intent: turn one full repository discovery into a runnable, repository-owned monitor, so later reviews start from recorded knowledge instead of rediscovering it.

`$CSM` below is this skill's directory. Write scratch files outside the repository.

1. **Inventory.** `python3 $CSM/scripts/child_skill.py discover --repo . --draft-spec <scratch>/spec.json`. Read `existing_children` first: an existing child means *Review* or *Refresh*, not bootstrap. Read `writable`: a read-only repository gets a provisional advisory review (see SKILL.md), never a persisted child.
2. **Decide package roots and scopes.** Keep packages whose stacks the bundled analyzers support; every other stack stays in `gaps` with the reason. Replace each `TODO` scope with the smallest meaningful scopes a reviewer would actually pick (feature folders, service layers, page/route entrypoints), each with a one-line purpose taken from the code.
3. **Read governing sources.** Open the `instruction_candidates` and `decision_dir_candidates`, plus anything they link. Add a `constraints[]` entry only for a statement the repository itself supports, cite its exact location, and record its authority and currency in the repository's own terms. Conflicting sources → one entry with `conflicts`; missing authority → an `unknowns` entry. Follow [agent-interpretation.md](agent-interpretation.md).
4. **Select rules.** For each smell category relevant to this repository, add a `rules[]` entry with selection, reason and evidence (a config line, a constraint source or a code location). Mark `enforcement: configured` only when an existing analyzer configuration already enforces it. Everything inferred stays `advisory`.
5. **Map data access** when the repository reads from a database or remote API: find the real query APIs (the client wrappers, not just the vendor SDK), their bounding calls (limit, range, single, page size) and pagination conventions, and the entrypoints whose load paths matter (pages, route handlers, jobs). Record them in `data_access`, with a `descriptor` per JS/TS query API so the data-access detector runs (it analyzes JS/TS only; render records generated gaps for everything else) ([data-access-review.md](data-access-review.md)), and cite any existing traces or query plans as `observations`. If the shared detectors cannot see a needed pattern, add a project-local detector under the child's `detectors/` with positive and negative fixtures under `fixtures/`, list it in `detectors`, and make `validate --run-fixtures` pass.
6. **Render and validate.** `python3 $CSM/scripts/child_skill.py render --repo . --spec <scratch>/spec.json`, then `validate --repo . --child <skills_dir>/<name> --run-fixtures`. Fix every error; re-run until valid.
7. **Prove it runs.** Execute the child's first scope command and confirm the result `status` per [call-contract.md](call-contract.md). `error` means the generated command is wrong; fix the spec and re-render.

**Done when** `validate` passes, one scope command has run with a recorded status, and every unsupported stack, missing analyzer and authority gap appears in the child's *Coverage gaps and unknowns*.

Bootstrap writes only inside the child directory: it never changes application code, CI, analyzer configuration or approved decisions to make a monitor fit.
