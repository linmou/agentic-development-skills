# Child skill format (`csm-child/1`)

Intent: define the repository-owned skill the meta-skill produces, so every bootstrap and refresh yields the same structure and `scripts/child_skill.py` can render, compare and validate it.

## Location and name

`<repo>/<skills dir>/<repo-slug>-code-smell-monitor/`. The skills dir follows the repository's existing convention (`child_skill.py discover` reports `skills_dirs` and a `proposed_skills_dir`; `.agents/skills` when none exists). The name always differs from `code-smell-monitor` so the child and the meta-skill never collide during skill discovery.

| File | Owner | Purpose |
|---|---|---|
| `SKILL.md` | generator + people | The deliverable: review workflow, commands, rule selection, constraints, data access, detectors, gaps, manual rules, exceptions, provenance summary. |
| `provenance.json` | generator | The spec, input fingerprints, discovery digest, managed-block hashes and copied-file hashes that the freshness check compares. Supports refresh; it is not a configuration surface. |
| `scripts/`, `references/` (copied) | generator | The child's own copies of the analyzers it runs and the guides it interprets with (`COPIED_SCRIPTS`, `COPIED_REFERENCES` in `child_skill.py`). The child never reaches outside its directory. Edits belong in `detectors/`; refresh refuses to overwrite an edited copy. |
| `detectors/<root>.json`, `detectors/<root>.query-apis.json` | generator | Local detector manifests passed as `--local-detectors`, and query-API descriptors for the shared data-access detector. |
| `detectors/`, `fixtures/` (other files) | agent + people | Optional project-local detector sources, each with positive and negative fixtures. |
| `.gitignore` | generator | Keeps `__pycache__/` out of version control. The copied scripts also disable bytecode writing, and render removes `scripts/__pycache__`. |

## SKILL.md ownership

- Frontmatter: `name`, `description` and `metadata.generated-by` are generated. The child declares no dependency on `code-smell-monitor` (a stale `requires` entry for it is removed). Every other frontmatter line, including lists and other `metadata` keys, is kept exactly as written.
- Coverage gaps: besides the spec's `gaps`, render adds generated gaps that a spec cannot omit:
  - from discovery: unsupported stacks, source outside every package root, discovered packages that no scope covers, unclassified file types (neither known source nor known non-source), and skill folders skipped under a top-level skills directory;
  - for data access the copied detector cannot analyze: query APIs without a descriptor, packages that are not JS/TS or that also hold other languages, and entrypoints that are not JS/TS files in an analyzed package.

  The *Data access* entrypoint table says which entrypoints the detector covers. Spec gaps with the same area take precedence.
- Frontmatter: `metadata` must be an indented block with its keys at one consistent indentation. An inline map, or a key with a value and more-indented lines below it, is an explicit render error. `validate` rejects duplicate keys and mixed indentation.
- Draft placeholders (a value starting with `TODO`) anywhere in the spec are validation errors.
- `<!-- csm:begin managed=ID -->`…`<!-- csm:end managed=ID -->` blocks are rewritten by `render`: `workflow`, `toolkit`, `packages`, `analyzers`, `rules`, `constraints`, `data-access`, `detectors`, `coverage`, `provenance`.
- `<!-- csm:begin manual=ID -->` sections (`manual-rules`, `exceptions`) and any text outside markers are never rewritten.
- A managed block whose content no longer matches its recorded hash was edited by hand. `render` refuses to replace it until the edit is moved to a manual section or `--overwrite-edited ID` is passed deliberately.

## Spec

The agent writes the spec; `child_skill.py discover --draft-spec` pre-fills inventory facts and `TODO` purposes. Every cited path must exist inside the repository; `validate_spec` rejects anything else.

| Key | Content |
|---|---|
| `schema` | `csm-child/1` |
| `repo_name`, `skills_dir`, optional `skill_name` | Identity and location. |
| `packages[]` | `root`, `stacks` (bundled-analyzer stacks only), `install`, `existing_checks`, `architecture`, `scopes[]` of `{name, paths, purpose}` inside the root. |
| `analyzers[]` | `{name, config, package, use}` for repository analyzer configs reviews rely on. |
| `rules[]` | `{id, category, selection: enabled|advisory|disabled, enforcement?: advisory|configured, config?, reason, evidence[]}`. `configured` requires `config` naming a listed analyzer configuration; nothing inferred becomes `configured`. |
| `constraints[]` | `{id, statement, sources[], authority, applies_to[], enforcement?, conflicts?}`. `authority` records the repository's own evidence for currency and approval in its own words. |
| `data_access` | `query_apis[]` of `{name, call, bounds, pagination, sources, packages?, descriptor?}` (`descriptor` per [data-access-review.md](data-access-review.md) enables the shared detector); `entrypoints[]` of `{name, paths, notes}`; `observations[]` of `{file, line, kind?, source, summary}` citing existing traces or query plans. |
| `detectors[]` | `{id, command: argv[], categories[], path, packages?, timeout?, fixtures: {positive[], negative[]}}`. `render` writes one `csm-detectors/1` manifest per package to `detectors/<root>.json`; the command placeholders and result format are documented in `scripts/local_detectors.py`. |
| `gaps[]`, `unknowns[]` | Unsupported stacks, missing analyzers, missing or conflicting authority, unread areas. |

Sources accept `path` or `path:line[-line]`. Fingerprints cover package manifests and lockfiles, analyzer configs, rule evidence, constraint sources, query-API sources and detector files, plus a discovery digest of package roots, stacks, analyzer configs and governing-document candidates (instruction files such as `AGENTS.md` and files in decision directories, by content hash), the directories holding source outside every package, and the set of unclassified file extensions. A new, removed or edited governing document marks *constraints* stale; new outside-package source marks *coverage* stale. Discovery skips skill folders (a folder holding a `SKILL.md` anywhere under a skills directory), not other code that lives under e.g. `skills/`. Fingerprints use content hashes only, so unchanged inputs re-render byte-identically.
