# Detector catalog and toolchain

Intent: pick review tools for a child skill from what its repository actually contains (languages, frameworks and libraries), install them without changing the repository, and prove that every review area is covered or knowingly left as a gap.

## Catalog (`catalog/catalog.json`, schema `csm-catalog/1`)

| Key | Content |
|---|---|
| `areas` | The ten review areas: `complexity`, `duplication`, `dead_code`, `static_safety`, `security`, `dependency_health`, `coupling`, `data_access`, `behavioral_redundancy`, `structured_parsing`. |
| `languages` | Language id → file extensions. |
| `frameworks[]` | `kind: "part"` frameworks split a package into parts by `paths` globs and detection `signals` (`deps_any`, `files_any`), optionally limited to `areas`; `kind: "library"` frameworks (database clients and similar) attach to parts by dependency or import, limited to their `languages`. |
| `tools[]` | `{id, areas, applies_to: {languages_any, frameworks_any, frameworks_none, libraries_any}, mode: static|runtime, maturity: stable|experimental|starter, install, run, output, options, rules, timeout, misses, fixtures: {positive[], negative[]}, requires?}`. |

`install.method` is one of:
- `builtin`: a suite inside `code_smell_monitor.py` (the Python and JS/TS suites, `gitleaks`). It may carry a `provision` recipe that installs its binary.
- `bundled`: a script shipped with this skill, such as `data-access-descriptors`, which needs `requires: ["query_api_descriptor"]`.
- `npm`, `pip` or `go`: a pinned `package` and `version`, installed into the child's `.tools/`.
- `system`: a binary that must already be on PATH.

`output` names how results are read: `csm`, `sarif`, or an adapter (`lizard_csv`, `jscpd_json`, `deno_lint_json`, `deno_check_text`, `squawk_json`). `run` placeholders: `{bin}`, `{rules}`, `{work}`, `{scope_paths}`, `{scope_file}`, `{repo}`, `{out}`, and `{file}`. A command with `{file}` runs once per scope file, for tools that take a single entry module such as `deno info`; a failed file becomes an omission, so the result is partial.

`starter` tools ship as small rule sets the agent is expected to extend for the repository. `experimental` and `starter` tools are advisory: their findings never block.

A run template must not write into the repository: pass the tool's flags that skip lockfiles and caches (for example `deno check --no-lock`), and send reports to `{work}` or `{out}`.

Adding a catalog tool needs positive and negative fixtures under `catalog/fixtures/<id>/`. Then run `python3 scripts/toolchain.py install --catalog --tools-dir <scratch>`: it installs every managed tool and runs each tool's fixtures. `CSM_LIVE_CATALOG=1 python3 -m unittest tests/test_catalog_tools.py` runs the same check.

## Parts and selection

`discover` assigns each production file to the first matching active part framework, or to its language when none matches. For PhishingTrainingProgram's `tutor-system`, for example, Supabase edge functions, SQL migrations and the React app become three parts. Each part keeps its own languages and libraries.

`catalog_candidates` lists, for each package, part and area, the tools that apply. They are ranked by stable before experimental before starter, then builtin before bundled before managed. `discover --draft-spec` pre-selects the first candidate for each area into `toolchain`, and leaves the rest as `gaps` with `TODO` reasons.

## Coverage rule

Every package × part × area cell must have one of:
- a `toolchain` entry whose tool applies to that part;
- a spec detector in that area;
- a `gaps` entry `{area, package, part, reason}`. Add `"not_applicable": true` when the area has nothing to review in that part of this repository (for example, data access in a harness with no database client). It renders as *not applicable*, not as a gap. A tool that could apply but is missing stays a plain gap.

`validate_spec` rejects any uncovered cell and names the candidates to choose from. Areas a part framework declares out of scope (for example `dead_code` for SQL) are not cells.

## Toolchain

`render` writes `toolchain.json` (schema `csm-toolchain/1`) and copies the selected tools' fixtures and rules.

- `child_skill.py install-tools --repo . --child <child>` (this skill only): installs once per repository into `<git common dir>/code-smell-monitor/tools/<child>`, so every worktree shares it, and links the child's `.tools/` there. npm packages go in `npm/`, pip packages in the `py/` virtual environment, Go binaries in `go/bin/`; then it runs `verify`.
- `verify` (the child's `scripts/toolchain.py`): positive fixtures must give findings and negative fixtures must be clean. The result is recorded per pinned version in `.tools/state.json`.
- `status` (the child's `scripts/toolchain.py`): the child's self-check before a review; exit 1 when a selected tool is missing, or unverified for its current pinned version (for example after `toolchain.json` changed).

The child's `toolchain.py install` refuses to run and points to `install-tools`. `.tools/` is git-ignored. Nothing goes into the repository's own manifests, lockfiles, CI or configuration. Worktrees on branches with different pins share one install, so a pin change shows as `unverified` in the other branch until it is reinstalled there.

A selected tool that is not installed reports `unavailable`, and one whose fixtures have not passed reports `unverified`; both leave coverage incomplete. A tool limited to parts that have no files in the scope reports `not_applicable`, which does not count against coverage.

Builtin tools are selected like any other tool. Each one names the runner `checks` it owns: for example, `js-knip` owns `knip_dead_code` and `knip_production`, and `js-depcheck` owns `depcheck` and `package_audit`. `render` writes the selected builtin tools and their parts into the package's detector manifest (`builtin`), and the runner then:
- runs only the selected checks;
- gives path-taking checks (ESLint, jscpd, madge, ruff, radon and the like) only the scope files of their parts, so ESLint can be kept off Deno edge functions while jscpd still covers them;
- runs whole-package checks (knip, depcheck, package audit, tsc, behavioral redundancy) only when the scope holds files of their parts.

Without a `builtin` list (direct contract calls, children from before the catalog), every builtin check runs as before. The draft spec selects every applicable builtin tool, because they need no install.

## SQL complexity

`sql-complexity` (bundled, `scripts/sql_complexity.py`) measures dollar-quoted `CREATE FUNCTION`/`PROCEDURE` and `DO` bodies the way lizard measures functions in other languages:
- cyclomatic complexity: IF, ELSIF, WHEN, LOOP, plus AND/OR in conditions, but not inside `(SELECT ...)` subqueries;
- length;
- nesting.

Comments, string literals, nested dollar-quoted strings (often JSON or prose seed data) and quoted identifiers are removed first. Bundled tools with a `run` template need no install, but `toolchain.py verify` still runs their fixtures.

## Tools the catalog lacks

The agent may add a tool under the spec's `local_tools[]` (same shape as a catalog tool) only when the repository allows it:

- `policy: {statement, sources[]}` must cite the repository's own rules that permit the tool: AGENTS.md or contributor guides, decision records, and dependency, license or security policy. If the repository has no such rule, ask the user and record the answer as an `unknowns` entry instead of adding the tool.
- Prefer pinned versions of widely used tools whose license the repository already accepts. Check the license against any policy the repository states.
- Ship positive and negative fixtures inside the repository, usually under the child's `fixtures/`.
- Local tool ids must not reuse catalog ids.

## Runtime detectors

Runtime tools (`mode: "runtime"`) need access the agent must not grant itself. Examples: a connection to a live database (`postgres-live-query-review`: `pg_stat_statements` and plain `EXPLAIN` plans), or edits to test configuration (query counters, N+1 detectors hooked into tests). They never run from scope commands. Whether they run at all is a **human decision**, and the meta-skill only provides the interface for it:

- **The tool describes the decision.** A runtime catalog or local tool carries `decision: {question, reads, risks, requires[], if_declined}`. `requires` lists the fields an approval must fill: `target` (which database or environment), `connection_env` (the *name* of an environment variable holding the connection string), and `edits` (files changed to enable the check). It may also list read-only `commands` to run once the check is approved.
- **The agent records the question, never the answer.** `discover --draft-spec` adds `runtime_checks[]` entries `{tool, package, parts, decision: "pending"}` for cells only a runtime tool could cover. Validation rejects a pending entry that carries `decided_by` or `decided_on`. A pending entry fills its coverage cell as *awaiting decision*, and `validate` warns while any decision is pending.
- **The child shows the question.** Its *Decisions for a human* section prints the question, what the check reads, the risks, what declining means, and exactly which fields to set. Agents show the question to the user verbatim and never ask for or store a credential.
- **A human decides:**
  - `decision: "approved"`: needs `decided_by`, `decided_on` and the `requires` fields. `connection_env` must be an environment variable name; a connection string is rejected. The cell then counts as covered (`runtime:<tool>`), and the child lists the read-only commands with that variable.
  - `decision: "declined"`: needs `decided_by`, `decided_on` and `reason`. The cell then needs a written gap.

The meta-skill ships no credentials and runs no live query itself. The commands only read statistics and plans (plain `EXPLAIN`, never `EXPLAIN ANALYZE`, which would execute the statement).
