---
name: code-smell-monitor
description: Meta-skill that generates and maintains a repository-owned code smell monitoring skill, and runs objective, scoped code quality analysis with shared analyzers. Use to bootstrap, refresh or run a repo-specific monitor, or for scoped tool-based analysis of complexity, duplication, dead or production-unused code, redundant implementations and execution paths, data-access smells, dependency coupling, static safety, security, dependency health or maintainability.
---

<!-- Updated 2026-11-30; base commit 10e2b51: meta-skill modes, child skill generation and refresh, local detectors (issue #28). -->

# Code Smell Monitor

## Purpose

This is a **meta-skill**. Its main product is a **child skill**: a repository-owned `SKILL.md` that records one repository's package roots, review commands, rule selection, governing constraints, data-access paths, local detectors, exceptions and provenance. Later reviews run the child and skip repository discovery.

Each child is **self-contained** and **stack-selective**. Bootstrap and refresh build the child in three layers:
1. **Universal baseline (20+ languages):** `code_smell_monitor.py`, `local_detectors.py` and `monitor_freshness.py` are copied into every child, providing language-agnostic complexity (`lizard`), duplication (`jscpd`), secret scanning (`gitleaks`), SARIF 2.1.0 ingestion and freshness checks.
2. **Stack enrichment:** deep Python adapters (`python_architecture.py`) or JS/TS compiler-API adapters (`behavioral_redundancy.cjs`, `data_access.cjs`, `focused_redundancy.py`, `compact_redundancy.py`) are copied only when the child's packages use those stacks; other ecosystems (`go`, `rust`, `java`, `kotlin`, `cpp`, `csharp`, `ruby`, `php`, `swift`, …) wire their native linters (`golangci-lint`, `cargo clippy`, `clang-tidy`, `pmd`, …) directly through SARIF (`"format": "sarif"`) or local detectors without carrying unused `.cjs` files.
3. **Repository enrichment:** the agent maps repository-specific query APIs, architectural boundaries and governing decisions into declarative multi-language AST rules (`ast-grep` / `opengrep` emitting SARIF), JS/TS `csm-query-apis/1` descriptors, or fixture-tested custom detectors under `detectors/`.

A child never calls, links to or requires this skill; it names this skill only as where its refresh comes from. This skill remains the source of those analyzers, the evidence and coverage semantics, and the versioned call contract.

Scripts own the **predictable mechanics**: deterministic repository inventory and reference hints (`discover`), managed-block rendering and ownership protection (`render`), self-contained input and structural freshness checks (`monitor_freshness.py`), core self-containment validation (`validate`), factual detector-capability columns, and honest runtime coverage statuses (`partial`, `incomplete`, `unavailable`). The agent owns **repository-specific judgment**: deciding scopes, evaluating authority of governing docs, selecting rules, and writing concise, repository-specific coverage `gaps` and `unknowns` in the spec.

## Choose a mode

Pick the mode before any other step. Check for a child with `python3 <this-skill>/scripts/child_skill.py discover --repo .`, which lists `existing_children` and `writable`.

| Situation | Mode |
|---|---|
| Another skill sends a versioned Request ([call-contract.md](references/call-contract.md)) | **Direct contract call**: run `scripts/code_smell_monitor.py` with the mapped flags and return the status. Never generate or refresh a child here. |
| A child exists and the user wants a review | **Review**: load the child skill and follow its *Review workflow*. |
| No child exists and the repository is writable | **Bootstrap**, then review through the new child. |
| The child's freshness check reports `stale`, `child_skill.py stale` reports `update_available`, or the user asks to update the monitor | **Refresh**. |
| No child exists and the repository is read-only, or the user declines persisting one | **Provisional advisory review**. |
| The user directly asks to review redundant code, unused implementations or repeated execution | **Focused redundancy review** ([focused-review.md](references/focused-review.md)), using the child's scopes when a child exists. |

### Direct contract call

Follow [call-contract.md](references/call-contract.md) and [review-workflow.md](references/review-workflow.md). The status rules in `contract.json` decide the result. `incomplete` is never clean. A caller that wants to use the repository's child skill follows [orchestration.md](references/orchestration.md).

### Review

Open `<skills dir>/<repo>-code-smell-monitor/SKILL.md` and follow its *Review workflow*. The child runs only its own copied scripts; it never invokes this meta-skill. When the child reports `stale`, the review continues, the affected sections are marked provisional, and a refresh is offered.

### Bootstrap

Follow [bootstrap.md](references/bootstrap.md). The child format is defined in [child-skill-spec.md](references/child-skill-spec.md). Bootstrap needs no user-authored requirements manifest and writes only inside the child directory.

**Done when** `child_skill.py validate` passes, one child scope command has run with a recorded status, and every coverage gap is listed in the child.

### Refresh

Follow [refresh.md](references/refresh.md). Re-examine only the inputs `stale` reports. Refresh rewrites only managed blocks and the copied toolkit, and never touches *Manual rules*, *Justified exceptions* or project-local detectors. Re-rendering unchanged inputs changes nothing.

**Done when** `stale` reports `fresh` and `validate` passes.

### Provisional advisory review

Run [review-workflow.md](references/review-workflow.md) directly on the smallest meaningful scope. `child_skill.py render --dry-run <scratch>` may preview the child that bootstrap would produce. The report states **"Provisional advisory review: no child skill was persisted"** and lists the discovery facts a later bootstrap would record.

## Shared analyzers

| Script | Role |
|---|---|
| `scripts/code_smell_monitor.py` | Versioned runner: universal baseline (`lizard`, `jscpd`, `gitleaks`), deep Python and JS/TS suites, architecture and behavioral redundancy, with explicit coverage. |
| `scripts/child_skill.py` | Child lifecycle: `discover`, `render` (`--dry-run`, stack-selective toolkit copies), `spec`, `stale` (child freshness plus `update_available`), `validate` (`--run-fixtures`, self-containment). |
| `scripts/monitor_freshness.py` | Polyglot repository inventory and the freshness check; copied into every child. |
| `scripts/local_detectors.py` | Runs a child's stack, SARIF 2.1.0 (`"format": "sarif"`, `{scope_paths}`) and project-local detectors (`--local-detectors`) with shared coverage semantics, and checks local rules against positive and negative fixtures. |
| `scripts/focused_redundancy.py`, `compact_redundancy.py` | Bounded evidence pages for redundancy reviews. |
| `scripts/data_access.cjs` | Descriptor-driven data-access candidates (unbounded reads, client-side pagination, over-fetching, N+1, repeated reads); see [data-access-review.md](references/data-access-review.md). |
| `scripts/behavioral_redundancy.cjs`, `source_inventory.cjs` | TypeScript compiler-API execution and source-navigation adapters. |
| `scripts/architecture_graph.py`, `python_architecture.py`, `requirement_interpretation.py` | Architecture graph adapters and the legacy requirements adapter. |

Runner flags, dependencies, outputs, tool policy and interpretation rules are in [review-workflow.md](references/review-workflow.md). Read [redundancy-review.md](references/redundancy-review.md) for redundant code or execution, and [agent-interpretation.md](references/agent-interpretation.md) for architecture- or requirements-aware findings.

## Boundaries

- Performance, load, scalability and performance-regression testing belong to the testing system. Data-access findings are static risks unless an existing trace or query plan is cited.
- Heuristics, inferred intent and observed conventions remain advisory. Only explicitly configured analyzer rules can block.
- Bootstrap and refresh write only the child directory. They leave application code, CI, analyzer configuration and approved decisions unchanged.

## Invocation contract

Another skill invokes this one through the versioned Request/Response in [references/call-contract.md](references/call-contract.md) (checkable projection: `contract.json`). The contract maps each Request field to a CLI flag and defines one result `status` (`complete`, `incomplete`, `blocking_violations`, `error`) from the exit code and `summary.json`, so callers never treat incomplete coverage as a clean result.
