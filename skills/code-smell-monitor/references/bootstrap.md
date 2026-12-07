# Bootstrap a child skill

Intent: turn one full repository discovery into a runnable, repository-owned monitor, so later reviews start from recorded knowledge instead of rediscovering it.

`$CSM` below is this skill's directory. Write scratch files outside the repository.

1. **Inventory.** `python3 $CSM/scripts/child_skill.py discover --repo . --draft-spec <scratch>/spec.json`. Read `existing_children` first: an existing child means *Review* or *Refresh*, not bootstrap. Read `writable`: a read-only repository gets a provisional advisory review (see SKILL.md), never a persisted child. Treat `packages`, `unowned_sources`, `extension_counts` and `gap_candidates` as reference hints, not final prose.
2. **Decide package roots, scopes and the toolchain.** Follow [catalog.md](catalog.md).
   - **Scopes:** replace each `TODO` scope with the smallest meaningful scopes a reviewer would pick: feature folders, service layers, page or route entrypoints, migration folders.
   - **Toolchain:** `packages[].parts` and `catalog_candidates` show, for each package, part and area, which catalog tools apply. Keep or change the drafted `toolchain` entries; add `parts` to an entry to limit it. A tool that `requires` a query-API descriptor is selected automatically once step 5 adds one.
   - **Gaps:** every drafted `gaps` entry with a `TODO` reason either becomes covered or gets a concrete, repository-specific reason. Use `gap_candidates` as hints for repository-level gaps.
   - **Missing tools:** add a `local_tools` entry only when the repository's own rules (AGENTS.md, decision records, dependency or license policy) allow it, and cite them in `policy.sources`. Runtime detectors need the user's approval before any test configuration changes (`runtime_checks`).
3. **Read governing sources.** Open the `instruction_candidates` and `decision_dir_candidates`, plus anything they link. Add a `constraints[]` entry only for a statement the repository itself supports, cite its exact location, and record its authority and currency in the repository's own terms. Conflicting sources → one entry with `conflicts`; missing authority → an `unknowns` entry. Follow [agent-interpretation.md](agent-interpretation.md).
4. **Select rules.** For each smell category relevant to this repository, add a `rules[]` entry with selection, reason and evidence (a config line, a constraint source or a code location). Mark `enforcement: configured` only when an existing analyzer configuration already enforces it. Everything inferred stays `advisory`.
5. **Map data access and repo-specific rules** when the repository reads from a database or remote API: find the real query APIs (the client wrappers, not just the vendor SDK), their bounding calls (limit, range, single, page size) and pagination conventions, and the entrypoints whose load paths matter (pages, route handlers, jobs). Record them in `data_access` ([data-access-review.md](data-access-review.md)) and cite any existing traces or query plans as `observations`:
   - **JS/TS packages:** add a `descriptor` per query API so `scripts/data_access.cjs` runs.
   - **Libraries with a starter rule set** (for example `ast-grep-firestore`): select it and extend its rules for the repository's own wrappers.
   - **Any language (Go, Python, Rust, Java, TS, …) or custom architectural rules:** author declarative `ast-grep` YAML rules (`ast-grep scan --rule {manifest_dir}/<rule>.yml --format sarif {scope_paths}` with `"format": "sarif"`) or custom detector scripts under the child's `detectors/`, with positive and negative fixtures under `fixtures/`, list them in `detectors`, and make `validate --run-fixtures` pass (or record unanalyzed query paths honestly in `gaps`).
6. **Render and validate.** `python3 $CSM/scripts/child_skill.py render --repo . --spec <scratch>/spec.json` (inspecting any advisory candidate warnings with repository judgment), then `python3 <skills_dir>/<name>/scripts/toolchain.py install` and `validate --repo . --child <skills_dir>/<name> --run-fixtures`. Fix every error; re-run until valid. Coverage errors name the uncovered package, part and area.
7. **Prove it runs.** Execute the child's first scope command and confirm the result `status` per [call-contract.md](call-contract.md). `error` means the generated command is wrong; fix the spec and re-render.

**Done when** `validate` passes, every selected tool is installed and verified, one scope command has run with a recorded status, and every unsupported stack, missing analyzer and authority gap appears in the child's *Coverage gaps and unknowns*.

Bootstrap writes only inside the child directory: it never changes application code, CI, analyzer configuration or approved decisions to make a monitor fit.
