# Child skill format (`csm-child/1`)

Intent: define the repository-owned skill the meta-skill produces, so every bootstrap and refresh yields the same structure and `scripts/child_skill.py` can render, compare and validate it.

## Location and name

`<repo>/<skills dir>/<repo-slug>-code-smell-monitor/`. The skills dir follows the repository's existing convention (`child_skill.py discover` reports `skills_dirs` and a `proposed_skills_dir`; `.agents/skills` when none exists). The name always differs from `code-smell-monitor` so the child and the meta-skill never collide during skill discovery.

| File | Owner | Purpose |
|---|---|---|
| `SKILL.md` | generator + people | The deliverable: review workflow, commands, rule selection, constraints, data access, detectors, gaps, manual rules, exceptions, provenance summary. |
| `provenance.json` | generator | The spec, input fingerprints, discovery digest, managed-block hashes and copied-file hashes that the freshness check compares. Supports refresh; it is not a configuration surface. |
| `scripts/`, `references/`, `catalog/` (copied) | generator | Copies of the analyzers, guides, catalog, and the selected catalog tools' fixtures and rules that the child uses (`copied_sources(spec)` in `child_skill.py`: core runner, freshness, local-detector, framework and toolchain scripts in every child; `.cjs` adapters only for JS/TS; `python_architecture.py` only for Python). The child never reaches outside its directory. Edits belong in `detectors/`; refresh refuses to overwrite an edited copy. |
| `detectors/<root>.json`, `detectors/<root>.query-apis.json` | generator | Per-package manifests passed as `--local-detectors`: the catalog and local detectors, `parts_order`, and `builtin` (the runner checks of the selected builtin tools, with their parts). Also the query-API descriptors for the shared data-access detector. |
| `detectors/`, `fixtures/` (other files) | agent + people | Optional project-local detector sources, each with positive and negative fixtures. |
| `toolchain.json` | generator | Selected tools (`csm-toolchain/1`): pinned install recipe, run template, fixtures, and the packages and parts each tool covers. Read by `scripts/toolchain.py`. |
| `.tools/` | `child_skill.py install-tools` | Symlink to the repository's shared install (`<git common dir>/code-smell-monitor/tools/<child>`): installed tools and `state.json` (fixture verification per pinned version). Git-ignored; never committed. The child's `toolchain.py status` self-checks it. |
| `.gitignore` | generator | Keeps `__pycache__/` and `.tools` out of version control (no trailing slash, so the symlink matches too). The copied scripts also disable bytecode writing, and render removes `scripts/__pycache__`. |

## SKILL.md ownership

- Frontmatter: `name`, `description` and `metadata.generated-by` are generated. The child declares no dependency on `code-smell-monitor` (a stale `requires` entry for it is removed). Custom keys, comments, block scalars, flow collections and nested `metadata` lists are preserved across refresh; `validate` rejects duplicate keys and self-containment violations without policing minor indentation choices.
- Coverage gaps and capability indicators: the agent owns `spec.gaps` and writes repository-specific gap entries using `discover`'s reference `gap_candidates` and `extension_counts` as starting hints. `render` writes `spec.gaps` verbatim (emitting non-blocking advisory `warnings` when candidate gaps go unmentioned rather than injecting boilerplate rows), renders explicit neutral fallback copy when `spec.gaps` is empty, and displays factual static detector columns per query API and entrypoint in *Data access*.
- Draft placeholders (a value starting with `TODO`) anywhere in the spec are validation errors.
- `<!-- csm:begin managed=ID -->`…`<!-- csm:end managed=ID -->` blocks are rewritten by `render`: `workflow`, `toolkit`, `packages`, `toolchain`, `analyzers`, `rules`, `constraints`, `data-access`, `detectors`, `coverage`, `provenance`.
- `<!-- csm:begin manual=ID -->` sections (`manual-rules`, `exceptions`) and any text outside markers are never rewritten.
- A managed block whose content no longer matches its recorded hash was edited by hand. `render` refuses to replace it until the edit is moved to a manual section or `--overwrite-edited ID` is passed deliberately.

## Spec

The agent writes the spec; `child_skill.py discover --draft-spec` pre-fills inventory facts and `TODO` purposes. Every cited path must exist inside the repository; `validate_spec` rejects anything else.

| Key | Content |
|---|---|
| `schema` | `csm-child/1` |
| `repo_name`, `skills_dir`, optional `skill_name` | Identity and location. |
| `packages[]` | `root`, `stacks` (any recognized language stack in `KNOWN_STACKS`: Python, JS/TS, Go, Rust, Java, Kotlin, C/C++, C#, Ruby, PHP, Swift, …), `install`, `existing_checks`, `architecture`, `scopes[]` of `{name, paths, purpose}` inside the root. |
| `analyzers[]` | `{name, config, package, use}` for repository analyzer configs reviews rely on. |
| `rules[]` | `{id, category, selection: enabled|advisory|disabled, enforcement?: advisory|configured, config?, reason, evidence[]}`. `configured` requires `config` naming a listed analyzer configuration; nothing inferred becomes `configured`. |
| `constraints[]` | `{id, statement, sources[], authority, applies_to[], enforcement?, conflicts?}`. `authority` records the repository's own evidence for currency and approval in its own words. |
| `data_access` | `query_apis[]` of `{name, call, bounds, pagination, sources, packages?, descriptor?}` (`descriptor` per [data-access-review.md](data-access-review.md) enables the shared JS/TS detector); `entrypoints[]` of `{name, paths, notes}`; `observations[]` of `{file, line, kind?, source, summary}` citing existing traces or query plans. |
| `detectors[]` | `{id, command: argv[], categories[], format?: 'csm'|'sarif', evidence_label?, shared?: bool, path?, packages?, timeout?, fixtures?: {positive[], negative[]}}`. Custom repo-local rules/scripts (`shared` false/omitted) require `path` and `fixtures`; external stack analyzers (`shared: true`, e.g. `golangci-lint` with `format: 'sarif'`) may omit synthetic fixtures. `render` writes one `csm-detectors/1` manifest per package to `detectors/<root>.json`. |
| `toolchain[]` | `{tool, package, parts?}`: a catalog or local tool selected for a package (optionally limited to parts it applies to). Runtime tools are rejected here. |
| `local_tools[]` | Tools the catalog lacks, in catalog tool shape plus `policy: {statement, sources[]}` citing the repository rules that allow them ([catalog.md](catalog.md)). |
| `runtime_checks[]` | `{tool, package, parts?, decision: pending|approved|declined, decided_by?, decided_on?, target?, connection_env?, edits?, reason?}`. The agent records only `pending`; a human sets `approved` (with `decided_by`, `decided_on` and the tool's `decision.requires` fields; `connection_env` is an environment variable *name*) or `declined` (with `reason`). See [catalog.md](catalog.md#runtime-detectors). |
| `gaps[]`, `unknowns[]` | Coverage gaps `{area, package, part, reason, not_applicable?}` for every package × part × area with no tool or detector, plus repository-level gaps `{area, reason}` (unsupported stacks, missing authority, unread areas). |

Sources accept `path` or `path:line[-line]`. Fingerprints cover package manifests and lockfiles, analyzer configs, rule evidence, constraint sources, query-API sources and detector files, plus a structural discovery digest of package roots, non-test production stacks, analyzer configs, governing-document candidates (instruction files such as `AGENTS.md` and files in decision directories, by content hash), directories holding non-test source outside every package, and top-level source directories. A new, removed or edited governing document marks *constraints* stale; new package roots, top-level source directories or outside-package source mark *coverage* stale, while dotfiles, Dockerfiles, `.pyi` type stubs, shell helper scripts and `.specify/` metadata do not trigger false staleness. Discovery skips skill folders (a folder holding a `SKILL.md` anywhere under a skills directory), not other code that lives under e.g. `skills/`. Fingerprints use content hashes only, so unchanged inputs re-render byte-identically.
