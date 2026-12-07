# Detector catalog and toolchain

Intent: pick review tools for a child skill from what its repository actually contains (languages, frameworks and libraries), install them without changing the repository, and prove that every review area is covered or knowingly left as a gap.

## Catalog (`catalog/catalog.json`, schema `csm-catalog/1`)

| Key | Content |
|---|---|
| `areas` | The nine review areas: `complexity`, `duplication`, `dead_code`, `static_safety`, `security`, `dependency_health`, `coupling`, `data_access`, `behavioral_redundancy`. |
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

`render` writes `toolchain.json` (schema `csm-toolchain/1`) and copies the selected tools' fixtures and rules. The child's `scripts/toolchain.py` does the rest:

- `install`: puts npm packages in `.tools/npm`, pip packages in the `.tools/py` virtual environment, and Go binaries in `.tools/go/bin`, then runs `verify`.
- `verify`: positive fixtures must give findings and negative fixtures must be clean. The result is recorded per pinned version in `.tools/state.json`.
- `status`: shows what is installed and verified.

`.tools/` is git-ignored. Nothing goes into the repository's own manifests, lockfiles, CI or configuration.

A selected tool that is not installed reports `unavailable`, and one whose fixtures have not passed reports `unverified`; both leave coverage incomplete. A tool limited to parts that have no files in the scope reports `not_applicable`, which does not count against coverage.

Builtin suites still run whole on any scope containing their language's files until their logic moves into catalog-style tools.

## Tools the catalog lacks

The agent may add a tool under the spec's `local_tools[]` (same shape as a catalog tool) only when the repository allows it:

- `policy: {statement, sources[]}` must cite the repository's own rules that permit the tool: AGENTS.md or contributor guides, decision records, and dependency, license or security policy. If the repository has no such rule, ask the user and record the answer as an `unknowns` entry instead of adding the tool.
- Prefer pinned versions of widely used tools whose license the repository already accepts. Check the license against any policy the repository states.
- Ship positive and negative fixtures inside the repository, usually under the child's `fixtures/`.
- Local tool ids must not reuse catalog ids.

## Runtime detectors

Runtime tools (`mode: "runtime"`: query counters, N+1 detectors hooked into tests, profilers) need changes to the repository's test configuration, so they never run from scope commands:

1. Explain to the user which test configuration would change and what the tool would report.
2. Only after the user approves, make the edits and record `runtime_checks[]` entries of the form `{tool, package, approved_by, edits[]}`.
3. Without approval, the area stays a `gaps` entry.
