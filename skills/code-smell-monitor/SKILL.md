---
name: code-smell-monitor
description: Meta-skill that generates and maintains a repository-owned code smell monitoring skill, and runs objective, scoped code quality analysis with shared analyzers. Use to bootstrap, refresh or run a repo-specific monitor, or for scoped tool-based analysis of complexity, duplication, dead or production-unused code, redundant implementations and execution paths, data-access smells, brittle structured-input parsing, dependency coupling, static safety, security, dependency health or maintainability.
---

<!-- Updated 2026-12-13: tool installs owned by this skill, shared per repository across worktrees; children self-check tools before reviews. (2026-12-07: detector catalog, per-part toolchain selection and coverage enforcement, issue #37.) -->

# Code Smell Monitor

## Purpose

This is a **meta-skill**. Its main product is a **child skill**: a repository-owned `SKILL.md` that records one repository's package roots, review commands, rule selection, governing constraints, data-access paths, local detectors, exceptions and provenance. Later reviews run the child and skip repository discovery.

Each child is **self-contained** and picks its tools from what the repository contains:
1. **Parts.** `discover` splits each package into parts: frameworks found by paths and dependencies (for example Supabase edge functions, SQL migrations, React), or else plain languages. Libraries such as database clients attach to the parts that use them.
2. **Catalog toolchain.** For each package, part and review area, the agent selects tools from the detector catalog (`catalog/catalog.json`) into the spec's `toolchain`. Every cell needs a selected tool, a detector or a written gap; `validate` enforces this. This skill's *Install tools* mode installs the pinned tools once per repository, shared by every worktree through the child's git-ignored `.tools/` link (never into the repository's manifests), and verifies each one against its fixtures; the child self-checks them before every review. See [catalog.md](references/catalog.md).
3. **Repository enrichment.** The agent maps repository-specific query APIs, boundaries and governing decisions into `csm-query-apis/1` descriptors, extends starter rule sets (`ast-grep` emitting SARIF), or writes fixture-tested detectors under `detectors/`. It may add tools the catalog lacks only as `local_tools` backed by the repository's own rules. Runtime detectors that edit test configuration need the user's approval first.

Only the scripts and guides the child's toolchain uses are copied into it.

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
| A child's tool self-check (`toolchain.py status`) fails, or after bootstrap or a toolchain change | **Install tools**. |
| The user directly asks to review redundant code, unused implementations or repeated execution | **Focused redundancy review** ([focused-review.md](references/focused-review.md)), using the child's scopes when a child exists. |

### Direct contract call

Follow [call-contract.md](references/call-contract.md) and [review-workflow.md](references/review-workflow.md). The status rules in `contract.json` decide the result. `incomplete` is never clean. A caller that wants to use the repository's child skill follows [orchestration.md](references/orchestration.md).

### Review

Open `<skills dir>/<repo>-code-smell-monitor/SKILL.md` and follow its *Review workflow*. The child runs only its own copied scripts; it never invokes this meta-skill. When the child reports `stale`, the review continues, the affected sections are marked provisional, and a refresh is offered.

### Bootstrap

Follow [bootstrap.md](references/bootstrap.md). The child format is defined in [child-skill-spec.md](references/child-skill-spec.md). Bootstrap needs no user-authored requirements manifest and writes only inside the child directory, plus the shared tool install that *Install tools* keeps in git's common dir.

**Done when** `child_skill.py validate` passes, *Install tools* verifies every selected tool, one child scope command has run with a recorded status, and every coverage gap is listed in the child.

### Refresh

Follow [refresh.md](references/refresh.md). Re-examine only the inputs `stale` reports. Refresh rewrites only managed blocks and the copied toolkit, and never touches *Manual rules*, *Justified exceptions* or project-local detectors. Re-rendering unchanged inputs changes nothing.

**Done when** `stale` reports `fresh` and `validate` passes.

### Install tools

Installing a child's catalog tools is this skill's job, never the child's. Run `python3 <this-skill>/scripts/child_skill.py install-tools --repo . --child <child>`. It installs the pinned tools once per repository into `<git common dir>/code-smell-monitor/tools/<child>`, verifies them against their fixtures, and links the child's git-ignored `.tools/` to that folder. Every worktree runs the same command and reuses the shared install. A real `.tools/` folder left by an older local install is reported, never replaced; remove it and re-run.

**Done when** the command exits 0 and the child's `toolchain.py status` exits 0.

### Provisional advisory review

Run [review-workflow.md](references/review-workflow.md) directly on the smallest meaningful scope. `child_skill.py render --dry-run <scratch>` may preview the child that bootstrap would produce. The report states **"Provisional advisory review: no child skill was persisted"** and lists the discovery facts a later bootstrap would record.

## Shared analyzers

| Script | Role |
|---|---|
| `scripts/code_smell_monitor.py` | Versioned runner: builtin Python and JS/TS suites (each only when the scope holds that language's files), `gitleaks`, architecture and behavioral redundancy, catalog and local detectors, with explicit coverage. |
| `scripts/frameworks.py`, `catalog/` | Detector catalog: framework and part detection, tool applicability and ranking, catalog validation. |
| `scripts/toolchain.py` | Verifies installed tools against fixtures; `status` is the child's self-check (exit 1 when a selected tool is missing or unverified). `install` runs only with `--catalog`, which tests every catalog tool. |
| `scripts/child_skill.py` | Child lifecycle: `discover`, `render` (`--dry-run`, toolchain-selective copies), `spec`, `stale` (child freshness plus `update_available`), `validate` (`--run-fixtures`, self-containment), `install-tools` (shared per-repository tool install). |
| `scripts/monitor_freshness.py` | Polyglot repository inventory and the freshness check; copied into every child. |
| `scripts/local_detectors.py` | Runs a child's stack, SARIF 2.1.0 (`"format": "sarif"`, `{scope_paths}`) and project-local detectors (`--local-detectors`) with shared coverage semantics, and checks local rules against positive and negative fixtures. |
| `scripts/focused_redundancy.py`, `compact_redundancy.py` | Bounded evidence pages for redundancy reviews. |
| `scripts/data_access.cjs` | Descriptor-driven data-access candidates (unbounded reads, client-side pagination, over-fetching, N+1, repeated reads); see [data-access-review.md](references/data-access-review.md). |
| `scripts/behavioral_redundancy.cjs`, `source_inventory.cjs` | TypeScript compiler-API execution and source-navigation adapters. |
| `scripts/brittle_parsing.cjs`, `python_brittle_parsing.py` | Scoped AST adapters for brittle regex/string-slicing parsing of structured input and source code (including tests, evals, and CI scripts); see [structured-parsing-review.md](references/structured-parsing-review.md). |
| `scripts/architecture_graph.py`, `python_architecture.py`, `requirement_interpretation.py` | Architecture graph adapters and the legacy requirements adapter. |

Runner flags, dependencies, outputs, tool policy and interpretation rules are in [review-workflow.md](references/review-workflow.md). Read [redundancy-review.md](references/redundancy-review.md) for redundant code or execution, [structured-parsing-review.md](references/structured-parsing-review.md) for brittle structured-input parsing, and [agent-interpretation.md](references/agent-interpretation.md) for architecture- or requirements-aware findings.

## Boundaries

- Performance, load, scalability and performance-regression testing belong to the testing system. Data-access findings are static risks unless an existing trace or query plan is cited.
- Heuristics, inferred intent and observed conventions remain advisory. Only explicitly configured analyzer rules can block.
- Bootstrap and refresh write only the child directory (and *Install tools* only the untracked shared install in git's common dir). They leave application code, CI, analyzer configuration and approved decisions unchanged.

## Invocation contract

Another skill invokes this one through the versioned Request/Response in [references/call-contract.md](references/call-contract.md) (checkable projection: `contract.json`). The contract maps each Request field to a CLI flag and defines one result `status` (`complete`, `incomplete`, `blocking_violations`, `error`) from the exit code and `summary.json`, so callers never treat incomplete coverage as a clean result.
