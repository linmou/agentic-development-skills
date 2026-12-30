# Agentic Development Skills

Intent: store skills for agentic coding, research experiments, and skill development in one public repository, while exposing each skill as an independent directory.
Updated: 2026-12-30
Commit: 80cfbbe (base revision for autoscilab v3.0.0)

## Layout

```text
agentic-development-skills/
  skills/<skill-name>/SKILL.md
  scripts/sync_skills.py
```

The repository has one Git history. Each skill remains self-contained under `skills/<name>/`, including optional resources.

Included skills:

- `fast-multi-agent-tdd`
- `code-smell-monitor`
- `diagnose-agentic-coding`
- `diagnose-agentic-behavior`
- `review-with-multi-debate`
- `auto-skill-test-improve-loop`
- `formalize-workflow-state-machine`
- `parallelize-workflow`
- `skill-contract` (formerly `skill-extract-verify`)
- `writing-great-skills`
- `handoff-context`
- `speckit-orchestrate`
- `auto-exp`
- `experiment-log-writer`
- `rubric-construction`
- `persist-rubrics-context`
- `autoscilab`
- `requirement-create` (draft)
- `requirement-lineage` (draft; step 11 designed, not yet run)

`code-smell-monitor` is a meta-skill: it generates and refreshes a repository-owned `<repo>-code-smell-monitor` child skill inside a target repository. Each child is self-contained: it carries copies of the analyzers and guides it runs, and needs no installed `code-smell-monitor`.

`persist-rubrics-context` requires `rubric-construction` to build rubric entries; install both directories together. Each publishes a `contract.json`, and the dependency is declared in `persist-rubrics-context`'s `metadata.requires`.

`requirement-create` places one requirement decision in a project's requirement hierarchy and starts one from nothing; the governance it writes (a rules file, a header in each document, copies of its check scripts) belongs to the project. `requirement-lineage` imports a brownfield project's scattered requirements into that hierarchy once, then hands over to `requirement-create`; it requires `requirement-create` and `review-with-multi-debate`, so install all three together.

After saving project memory, `persist-rubrics-context` maintains `.co-improvement/learnt/README.md` and a pointer from `AGENTS.md` or `CLAUDE.md`. The guide explains how another agent can read contexts, select rubrics, and interpret scores using repository files. Rubric counterexamples state their adjacent score and boundary reason; construction checks their consistency with the anchor rules.

`autoscilab` runs hypothesis-testing experiment loops (comparison, improvement and model-based) and records findings in a `knowledge.md` that later runs read first. It requires `experiment-log-writer`; model-based experiments also need Python with `numpy` and `scipy`. It is the intended replacement for `auto-exp`, which stays until `autoscilab` v3 has passed a trial of each kind.

`auto-exp` requires `experiment-log-writer`; install both directories together. The dependency is declared in `auto-exp`'s `metadata.requires` and checked against `experiment-log-writer/contract.json`. The writer includes its versioned call contract and experiment log template. Both skills were imported from the local Codex skill collection with their workflow and UI metadata preserved. The `~/.codex/prompts/auto_exp.md` mention in `auto-exp` identifies a legacy invocation trigger; that prompt file is not a runtime dependency.

## Skill contracts

A skill that other skills call can publish `contract.json` (format `skill-contract/1`); callers declare `metadata.requires: <skill>@<range>` and ship call examples under `references/calls/<callee>/`. Check every contract and caller in a skill root with:

```bash
python3 skills/skill-contract/scripts/check_contracts.py skills
python3 skills/skill-contract/scripts/check_contracts.py ~/.codex/skills ~/.claude/skills
```

See `skills/skill-contract/references/contract-format.md`.

## Runtime links

Build or refresh links into a single runtime directory with (`scripts/link_skills.sh` is deprecated and removed in favor of `scripts/sync_skills.py`):

```bash
python3 scripts/sync_skills.py ~/.agents/skills
```

To sync via a canonical hub (`~/.agents/skills`) to multiple agent runtimes, prune broken symlinks, and install `main`-branch-only git hooks (`post-merge`, `post-commit`, `post-rewrite`, `post-checkout`):

```bash
python3 scripts/sync_skills.py \
  --hub ~/.agents/skills \
  --target ~/.claude/skills \
  --target ~/.gemini/skills \
  --target ~/.gemini/config/skills \
  --prune \
  --skip-conflicts \
  --install-git-hooks
```

The positional form `python3 scripts/sync_skills.py /path/to/runtime/skills /path/to/agentic-development-skills` is also supported. The syncer scans only direct children containing `SKILL.md`, is idempotent, never overwrites a real path or conflicting symlink, and rejects source/destination collisions.

## GitHub migration

The former `robust-tdd-skills` submodule umbrella has been converted to this flat monorepo. Standalone source repositories are documented in [MIGRATION.md](MIGRATION.md); they are not deleted by this local conversion.

Clone normally:

```bash
git clone https://github.com/linmou/agentic-development-skills.git
```

Then create runtime links from the clone as shown above.
