# Brittle structured-input and source parsing review

Intent: identify regexes and ad-hoc string slicing used as substitutes for grammar-aware parsers on structured input (programming-language source code, SQL, JSON/YAML/TOML, HTML/XML, Markdown), prioritizing nested structures and source-level assertions that can falsely pass. All findings are **advisory, report-only**, and never trigger automatic code edits or CI-blocking verdicts.

## 1. Smell definition and scope

Regexes are well suited to lexical matching and anchored fixed-format validation, not recursive or context-sensitive grammars. Parsing structured text with regexes or `indexOf`/`slice`/`split` silently breaks on:
- **Nested delimiters** (e.g., `/function foo[\s\S]*?\}/` stopping at the first nested inline `}` or routing table `{ ... }`).
- **Escaped strings and comments** (e.g., `/"prompt":\s*"([^"]*)"/` truncating at `\"`, or `text.includes("export function ...")` matching commented-out declarations).
- **Repeated property names in unrelated scopes** (e.g., `source.slice(source.indexOf(MARKER))` followed by `/temperature:\s*(\d+(?:\.\d+)?)/` binding to a later function or nested object).
- **Reordered declarations and fragile source assertions** (e.g., `source.slice(indexOf(a), indexOf(b))` paired with `.not.toContain(...)` vacuously passing on an empty slice, or a helper returning whole-file source after checking `indexOf(fnName)`).

Include **production code, tests, evaluation harnesses, and CI scripts** whenever they fall inside the requested scope.

## 2. Deterministic tools vs. agent review

| Layer | Responsibility |
|---|---|
| **Bundled AST adapters** (`scripts/brittle_parsing.cjs` via TypeScript Compiler API; `scripts/python_brittle_parsing.py` via Python stdlib `ast` + `tokenize`) | Deterministically inspect AST extraction, slicing, and assertion patterns plus intra-module input provenance without executing target code. Emit `suspected_mismatch` candidates with location, input format, provenance, extraction logic, failure mechanism, limitations, and remediation options. Report `unavailable` (missing `typescript` -> exit `127`) or `partial` (parse errors / file limit) explicitly. |
| **Agent contextual review** | Traces cross-module or runtime input provenance, filters legitimate lexical/validated uses, and applies the **counterexample gate** below to separate confirmed failures from suspected mismatches. |

Never build a universal regex-over-source detector for this smell. For unsupported stacks (Go, Rust, Java, etc.), use a language-aware AST tool (such as `ast-grep` SARIF rules via `--local-detectors`) when available, or record an explicit coverage gap.

## 3. Classification: `confirmed_structural_failure` vs. `suspected_mismatch`

- **`confirmed_structural_failure`**: Promote a candidate only when you can construct a minimal, **grammar-valid counterexample** for the target format (e.g., an inline `{ a: 1 }` block, an escaped quote `\"`, a `//` comment containing the property name, reordered declarations, or an unrelated function holding the asserted token) that causes the extraction logic to return the wrong value or causes a source-level assertion to falsely pass. Cite the exact counterexample in the report.
- **`suspected_mismatch`**: Keep this classification when the extraction uses regex/slicing on structured input, but dynamic runtime invariants, upstream sanitization, or formatting guarantees cannot be confirmed statically. State what remains unverified.

## 4. Remediation hierarchy

1. **Preferred — eliminate unnecessary text parsing:** Export and consume a shared typed configuration, constant, or runtime-neutral contract module instead of scraping source files or serialized text.
2. **Parser alternative:** When cross-runtime static inspection or external text parsing is unavoidable (e.g., a Node test checking a Deno-only Edge Function), use an established grammar-aware parser:
   - JS/TS source: TypeScript Compiler API (`ts.createSourceFile`) or ESLint/tree-sitter AST
   - Python source: stdlib `ast` + `tokenize`
   - JSON/YAML/TOML: `JSON.parse` / `json.loads` / `tomllib.loads` / `yaml.safe_load` + schema validation
   - SQL: `libpg_query` / `pgsql-ast-parser` / `sqlglot` / `pglast`
   - HTML/XML: `parse5` / `cheerio` / `jsdom` / `html.parser` / `ElementTree`
   - Markdown: `remark` / `markdown-it` / `markdown-it-py`

## 5. Exclusions (do not flag indiscriminately)

- **Anchored fixed-format scalar validation**: UUIDs, ISO dates, SHA-256 hex digests, semver strings, option IDs (`/^[A-D]$/`), slugs (`^...$`).
- **Lexical tokenization and normalization**: `.trim()`, `.split(/\r?\n/)`, `.split(/\s+/)`, whitespace collapsing, file-extension filters.
- **Narrow checks on already-parsed or validated values**: checking fields returned by `JSON.parse`, `ts.createSourceFile`, `ast.parse`, or a schema validator (Zod, Ajv, Pydantic).
- **Single-line log/error assertions** (`expect(...).toThrow(/.../)`, `assert.rejects`) and **natural-language / chat parsing** (e.g., matching learner free-text answers like `Option B`) unless it is claiming to parse a formal grammar.

## 6. Child-skill Bootstrap and Refresh notes

- **Nested packages & root evals/tests**: When evaluation or integration scripts live above a nested JS/TS package root (e.g., `evals/` or `tests/integration/` reading a nested `tutor-system/` package), `brittle_parsing.cjs` accepts `--ts-from <package-dir>` to resolve `typescript` from that package without copying dependencies.
- **Justified exceptions**: Record legitimate domain-specific lexical parsers (such as natural-language chat answer parsers) under the child skill's *Justified exceptions* section with provenance so `refresh` preserves them.
- **Read-only repositories**: Run as a provisional advisory review to an external `--out` directory without persisting a child skill or modifying target files.

## 7. Agent-level evaluation cases

| Case | Expected outcome |
|---|---|
| `source.slice(source.indexOf(MARKER))` + property regexes on `.ts` source | `confirmed_structural_failure` once counterexample (repeated property in nested/later scope or comment) is shown; recommend shared typed config or `ts.createSourceFile` |
| Non-greedy function-body or routing-table regex stopping at nested `}` | `confirmed_structural_failure` with nested `{}` counterexample |
| `slice(indexOf(a), indexOf(b))` + `.not.toContain(...)` source drift test | `confirmed_structural_failure` (reordered/missing marker yields empty slice and vacuous pass) |
| Whole-file `assert.match(edgeSource, /temperature:\s*0\.3/)` after `indexOf('prepareTurn')` | `confirmed_structural_failure` (out-of-function match falsely passes) |
| Regex extraction on dynamic `input` string whose runtime format is unknown | `suspected_mismatch` with explicit limitation on dynamic runtime values |
| Anchored UUID/ISO-date regex, `.split(/\r?\n/)`, `JSON.parse` + schema check | No finding |
| Natural-language learner chat option parser | No finding (or recorded justified exception in child skill) |
| Missing `typescript` package when scanning JS/TS | `unavailable` coverage (`coverage.complete = false`), never clean |
