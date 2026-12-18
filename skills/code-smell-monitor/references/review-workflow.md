# Review workflow

Intent: one source of truth for how a scoped review collects deterministic evidence and interprets it. Generated child skills carry a copy of this file; their own *Review workflow* fixes scope and commands, and this file governs interpretation.

`<skill>` below is the directory of the skill this file belongs to; its `scripts/` holds the analyzers.

The bundled runner collects deterministic signals; **you**, the agent, own tool selection, source authority, interpretation and the final issue-oriented report. No user-authored requirements manifest or configured architecture rules are prerequisites for an advisory review. For architectural or requirements-aware findings, read [agent-interpretation.md](agent-interpretation.md).

## Running the shared analyzers

```bash
python3 <skill>/scripts/code_smell_monitor.py --repo <package-root> --scope path/to/module path/to/file.py --install never
```

- `--architecture` adds package-wide dependency-graph analysis (dependency-cruiser for JS/TS, a bundled static AST import adapter for Python that never executes target code). Cycles are structural facts; high fan-in/out are review candidates. Only explicitly configured `error` rules are CI-blocking. Missing tools or unresolved imports produce unavailable or partial coverage, never a clean scan. See [architecture-analysis.md](architecture-analysis.md).
- `--architecture-only` runs architecture adapters without unrelated detectors.
- `--requirements path.json` is a legacy, optional evidence-mapping adapter; never ask the user to author it. When mappings cite documents above a nested package root, add `--workspace-root` (it must contain `--repo`). Its quote/hash/path checks do not establish decision authority.
- `--install missing` (the CLI default) may install Python tools with `pip --user` and fetch JS tools with `npx --yes`; use it only when network and environment changes are allowed. Child skills and offline regression tests use `--install never`, which reports missing tools as unavailable coverage.

Dependencies: Python 3.10+. Python stacks use `ruff`, `radon`, `vulture`, `bandit`, `mypy`. JS/TS stacks need Node.js with `npm`/`npx` and the project's installed dependencies; the behavioral adapter also needs `typescript` resolvable from the package or the monitor's Node environment. The monitor never installs project dependencies; install them with the repository's own lockfile command (`npm ci`, `pnpm install --frozen-lockfile` or `yarn install --immutable`, only the one that matches) when allowed.

## Steps

1. **Select the smallest meaningful scope.** Prefer, in order: specific files for a localized edit; a package or module directory; `--scope . --changed-only` for Git-changed files; `--scope .` only for architecture, dependency, security or release-readiness questions. For nested applications or monorepos run once per package root so config, local binaries and lockfiles resolve, and aggregate only after each pass has a coverage status.
2. **Prefer the repository's established tools.** Use its linters, build scripts and graph analyzers alongside the bundled runner; use another existing analyzer directly when the runner cannot cover the stack.
3. **Execute and assess coverage.** Inspect detector statuses, effective package roots, unresolved imports, omitted files and raw evidence. Missing or failed checks mean incomplete coverage, never clean findings. Graph-wide checks may cover a wider scope than file-level checks. For JS/TS compare normal Knip with production-only Knip and report candidates present only in production results, without deleting tests or claiming they are only test-referenced. For an initial JS/TS redundancy index run `python3 <skill>/scripts/compact_redundancy.py --report-dir <out> --scope-from-report --section checks`, then the `knip`, `behavioral` and `clones` sections as relevant.
4. **Inspect redundant implementations, execution, and structured-input parsing.** `behavioral_redundancy.cjs` runs automatically for supported JS/TS packages; read `summary.json.behavioral_redundancy` and `raw/behavioral_redundancy.json`, and follow [redundancy-review.md](redundancy-review.md). `brittle_parsing.cjs` (JS/TS) and `python_brittle_parsing.py` (Python) inspect the requested scope (including tests, evals, and CI scripts when in scope) for brittle regex/string-slicing extraction of structured inputs; read `summary.json.structured_parsing` and `raw/brittle_parsing.json` / `raw/python_brittle_parsing.json`, and follow [structured-parsing-review.md](structured-parsing-review.md). Imports alone do not prove execution; AST candidates alone do not prove runtime failure without a grammar-valid counterexample. Never claim safe deletion or auto-edit target code.
5. **Interpret structural findings against real code and the project's own intent.** Distinguish measured facts from review candidates; investigate actual module responsibilities before relating a finding to any source. Cite code locations, tool evidence and exact source locations. Explain plausible impact, alternatives and discriminating checks. Distinguish an enforceable current decision from proposed, uncertain, historical or superseded intent using the repository's own conventions.
6. **Report within `code_smell_report.md` and `summary.json`.** Group repeated symptoms, prioritize consequential candidates, preserve uncertainty, and propose follow-up verification separately. No semantic interpretation alone constitutes a configured-rule or behavioral violation. Issue creation requires an explicit request. For redundancy reviews, retain source-supported in-scope findings even when impact is small; keep candidates lacking source or consumer validation separate and state the missing evidence.
7. **Re-run the same request after changes** and compare like-for-like reports.

**Done when** each surfaced issue has observable evidence, a confidence/epistemic label, grounded repository context when available, and the unverified portion stated; coverage gaps and document-authority gaps are visible. A repository with no authoritative requirements still receives a useful structural report.

## Outputs

The runner writes under `--out` (relative to the working directory) or `<repo>/.code-smell-monitor/<timestamp>/`:

- `code_smell_report.md`: summary, category coverage, commands, exit codes, ranked signals.
- `summary.json`: stack detection, detector `status` (`clean`, `findings`, `failed`, `unavailable`, `timed_out`), effective scope, category coverage, command metadata, headline metrics, `behavioral_redundancy`, `structured_parsing`, and optional `architecture`. Nonzero analyzer exit codes can mean findings rather than an execution failure.
- `raw/`: exact tool outputs for auditability. Exclude `.code-smell-monitor/` from Git as needed.

## Tool policy

- Catalog tools selected in the child's `toolchain` ([catalog.md](catalog.md)): `lizard`, `jscpd`, `deno lint`, `deno check`, `squawk` for SQL migrations, starter `ast-grep` rule sets, plus native stack linters (`golangci-lint`, `cargo clippy`, `clang-tidy`, `pmd`, …) and declarative `ast-grep` / `opengrep` rules plugged into `--local-detectors` with `"format": "sarif"`.
- Python: `ruff`, `radon`, `vulture`, `bandit`, `mypy`.
- JS/TS: project `lint`/`typecheck` scripts, `eslint`, `tsc --noEmit`, `jscpd`, `knip` (normal and `--production`), `madge`, `depcheck`, package-manager audit. Treat dead-code findings as suspected when routing, dynamic imports, registries, external consumers, plugin hooks or framework conventions hide callers; keep tests intact.
- Hard-coded secrets: Gitleaks or an equivalent scanner. A regex search or another tool's clean result is not evidence that secrets are absent. Gitleaks exit `1` means findings to inspect; exit `127` means unavailable coverage.
- Read [tool_matrix.md](tool_matrix.md) before adding a tool or interpreting a smell category.

## Interpretation rules

- An agent's source-backed architectural interpretation differs from the legacy JSON adapter's path-match association; label them separately.
- Proposals and future-state decisions are intent, not current enforcement. Use repository evidence to separate known migration debt from new violations.
- Never manufacture a design record, responsibility mapping, requirement or enforcement contract from filenames, layout or framework conventions.
- Report suspected, not certain, dead code in framework-heavy or plugin-based projects.
- Keep semantic responsibility issues as review prompts unless a tool gives direct evidence.
- Report failed tool commands; they are evidence about project setup.
- Report each smell category as covered, failed, unavailable or not applicable, with the command and package root; headline counts alone never establish a complete scan.
