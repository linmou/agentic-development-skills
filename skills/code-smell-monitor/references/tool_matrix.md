# Code Smell Monitor Tool Matrix

Intent: Map smell requirements to common deterministic tools so the monitor stays objective and avoids fake certainty.

## Complexity

- SQL and PL/pgSQL (dollar-quoted function, procedure and DO bodies): bundled `sql-complexity`.
- Catalog `lizard` (Go, Rust, Java, Kotlin, C/C++, C#, Ruby, PHP, Swift, Scala, and TypeScript in Deno edge functions): cyclomatic complexity, function length and parameter counts.
- Python: `radon cc` for cyclomatic complexity, `radon mi` for maintainability index, `ruff` rule families for long/complex functions when configured.
- JavaScript/TypeScript: `eslint` with project rules when available. Without project config, treat complexity output as incomplete rather than inventing metrics.

## Duplication

- `jscpd`: builtin for JS/TS; catalog `jscpd` for other languages including SQL. It skips files below its minimum token count and then reports partial coverage.
- Semantic duplication is a review prompt only. Use repeated tool findings, file names, and recurring function names as evidence.

## Dead or Unused Code

- Python: `ruff` for unused imports and variables, `vulture` for suspected unused functions/classes/modules.
- JavaScript/TypeScript: `eslint` for unused variables/imports, ordinary `knip` for unused files/exports/types/dependencies, `knip --production` for candidates lacking production consumers (tests remain intact), and `depcheck` for an additional suspected-unused-dependency signal.
- Other ecosystems (Go, Rust, Java, C++, …): wire the stack's native SARIF-emitting analyzer (`golangci-lint run --output.sarif.path={out} {scope_paths}`, `cargo clippy` / `cargo-sarif`, `clang-tidy`, `pmd`) into `--local-detectors` with `"format": "sarif"`, `"shared": true`.
- Compare equivalent files/exports in normal and production Knip JSON; production-only candidates are not guaranteed test-only, since configuration, entrypoints, external API consumers and dynamic resolution affect reachability.
- Dynamic imports, decorators, routing, registries, plugin hooks, and reflection make dead-code findings suspect.

## Redundant Implementations and Execution

- Imported-by does not mean invoked-by. For independently reachable alternative implementations, follow caller/callee relationships, inputs and returned effects, and optional refactor history. Only report observed overlap and explicit limitations.
- For repeated execution, inspect event/trigger -> function -> resource-operation chains, including framework effects/subscriptions when supported. Detect comparable resource reads/writes with matching keys and overlapping triggering conditions; do not infer redundancy from the same endpoint or table alone.
- For JS/TS, the bundled `behavioral_redundancy.cjs` uses the TypeScript compiler API to build bounded interprocedural call paths and flag React state/effect resource overlap, direct repeated reads and periodic fresh state allocations. It records raw/summary/Markdown signals; it neither executes target code nor decides whether behavior is redundant.
- For additional cases and unsupported stacks, prefer established language-appropriate AST/call-graph/data-flow tools and repo-native diagnostic instrumentation; the agent interprets the findings. When trigger/resource identity is uncertain, report the missing evidence. No universal fixed script can accurately infer arbitrary framework semantics.
- Test coverage or a matching requirement does not guarantee minimal implementation. Intentional retry, recovery, fallback and idempotent reads are counterexamples.

## Structured Input and Source Parsing

- **Scope:** Report-only detection of regexes or ad-hoc string slicing/splitting used as a substitute for a grammar-aware parser on structured formats (programming-language source code, SQL, JSON/YAML/TOML, HTML/XML, Markdown), prioritizing nested structures and source-level assertions that can falsely pass. Include CI, tests, and evaluation scripts whenever they are in scope.
- **JavaScript/TypeScript:** Builtin `brittle_parsing.cjs` (`js-brittle-parsing`) uses the TypeScript Compiler API (`ts.createSourceFile`) to inspect AST extraction/slicing/assertion patterns and intra-module input provenance without executing target code. Requires `typescript` resolvable from `--ts-from`, the analyzed package, or the monitor Node environment; reports `unavailable` (exit `127`) when missing and `partial` on parse errors.
- **Python:** Builtin `python_brittle_parsing.py` (`py-brittle-parsing`) uses Python stdlib `ast` + `tokenize` with the same AST provenance model and coverage semantics without importing or executing target code.
- **Other stacks:** Extend only when a language-aware AST tool exists (e.g., declarative `ast-grep` / `opengrep` SARIF rules or repo-native AST linters wired via `--local-detectors`); otherwise record an explicit coverage gap rather than silently passing or writing a universal regex-over-source detector.
- **Deterministic tool vs. agent review:** Automated AST adapters emit advisory `suspected_mismatch` candidates with source location, input format, extraction logic, failure mechanism, limitations, and two-tier remediation. The agent verifies runtime/cross-module provenance and promotes a finding to `confirmed_structural_failure` only with a reproducible grammar-valid counterexample (nested delimiters, escaped quotes, comments, reordered declarations, or out-of-scope assertion match). See [structured-parsing-review.md](structured-parsing-review.md).
- **Exclusions:** Do not flag ordinary lexical tokenization (`.trim()`, `.split(/\r?\n/)`, `.split(/\s+/)`), anchored fixed-format scalar validation (`^...$` UUID, date, hex, semver), single-line log/error assertions (`toThrow`), narrow checks on already-parsed structures (`JSON.parse`, `ts.createSourceFile`, `ast.parse`, schema validators), or natural-language / chat matching by default.

## Coupling and Dependencies

- Deno code (Supabase edge functions): catalog `deno-cycles` reads the `deno info` module graph for import cycles, because madge cannot resolve URL or `npm:` imports.
- JavaScript/TypeScript: `madge` for circular dependencies and dependency graph evidence.
- Python: prefer import-linter or pydeps only when already present in the project; the bundled script avoids forcing a project-specific architecture model.

## Type and Static Safety

- Python: `mypy`.
- JavaScript/TypeScript: package `typecheck` script when available, otherwise `tsc --noEmit` when TypeScript is detected.

## Security and Dependency Health

- Python: `bandit` for code-level security. Use the project dependency manager audit only if already configured.
- JavaScript/TypeScript: `npm audit`, `pnpm audit`, or `yarn npm audit` according to the lockfile/package manager.
- Separate dependency vulnerabilities from code-level unsafe patterns.
- Repository secrets: Gitleaks or an equivalent secret scanner when available. Record the scanner as unavailable when it is not installed.

## Observability and Debuggability

- Use lint and security tools for obvious unsafe constructs.
- Treat swallowed exceptions, empty handlers, print/debugger usage, and missing timeouts as review prompts unless a configured lint rule reports them.

## Installation Boundary

- Install missing monitor tools only for detected stacks.
- Prefer local project tools and scripts first.
- Use `--install never` for locked-down environments.
- Do not install heavyweight or language-server-specific tools unless the project stack makes them relevant.
