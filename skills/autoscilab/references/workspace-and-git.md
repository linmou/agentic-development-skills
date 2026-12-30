# Workspace and Git

Intent: keep each experiment isolated, reproducible from Git, and free of generated bulk.

## Worktree

1. Read the repository guidance closest to the experiment area.
2. Check the branch, worktrees and working-tree status. If the checkout is dirty, tell the user what is uncommitted; a new worktree will not contain it.
3. Use the workspace the caller named. Otherwise reuse a worktree that clearly belongs to this experiment, or create one following the repository's branch conventions. Ask only when inspection cannot establish a safe choice.
4. Leave changes that were there before out of your commits, unless the user says they belong to the experiment.

## Experiment directory

Resolve `experiment_root` as `contract.json` states, then create a new `YYYY-MM-DD-<slug>` child:

```text
<experiment_root>/
  knowledge.md            findings shared by all experiments under this root
  YYYY-MM-DD-<slug>/
    experiment_log.md     written by experiment-log-writer
    ...                   scripts, configs, prompts, compact summaries
    runs/<run-id>/        raw outputs
    engine/               model-based experiments only
```

Predictions are committed before each run, so `experiment_root` must be somewhere Git can version: in the worktree, or in another repository, whose branch then holds the experiment's commits. If it is ignored by Git or outside every repository, stop before writing and ask the user to choose another root or approve creating a repository there.

## Naming

Every experiment directory (`YYYY-MM-DD-<slug>`), branch (`exp/<slug>`, unless the repository uses another prefix), and log path must use a descriptive, lowercase hyphenated `<slug>` that states the intervention, factor, or phenomenon being tested, so a reader unfamiliar with the chat can tell what the experiment is about from the path or branch alone.

- **Avoid** generic slugs: `2026-12-30-attempt`, `2026-12-30-test2`, `2026-12-30-exp1`, `exp/run`, `exp/study`.
- **Use** self-explanatory slugs: `2026-12-30-diagnosis-guided-retry`, `2026-12-30-workflow-enforcement`, `exp/diagnosis-guided-retry`.

## Findings on other branches

`knowledge.md` travels with its branch, so earlier findings may not be in this worktree. Look for them before the first hypothesis:

```bash
git log --all --oneline --decorate -- <experiment_root>/knowledge.md
git show <branch>:<experiment_root>/knowledge.md
```

If an unmerged branch holds findings that cover this question, start the new worktree from that branch when it is safe to, or else read them with `git show` and cite each ID with its branch. When branches that both added findings are merged, keep both sets.

## What Git tracks

Set the ignore rules before generating outputs: `.gitignore` for generated output folders, `.git/info/exclude` for noise specific to this machine.

| Track | Keep out of Git |
| --- | --- |
| Code, configs and prompts that define a run | Datasets that can be rebuilt from an identified source |
| `experiment_log.md`, `knowledge.md`, compact summaries | Raw predictions, conversations, rollouts and other `runs/` bulk |
| Dataset identifiers, selection rules, hashes, manifests | Console logs, traces, caches, training checkpoints |
| Everything in `engine/`: it is compact, and resuming needs all of it, including `state.json` and `fits.json` | Credentials, private endpoints, user data |

Raw evidence kept out of Git needs a durable location. Record its location, content hash, generation command, run ID, file count and size in the log. Ask the user before dropping evidence that can be neither regenerated nor found elsewhere. If a generated file is already tracked, untrack it and keep the local copy.

Delete only temporary test scripts you created during this work; anything else needs the user's permission.

## Commits

Each pass of the loop makes two commits:

1. **Plan**, before the run: the log's plan entry and the code or config it will use.
2. **Iteration**, after judging: results summary, log entry, findings and any documentation the change affects.

Before each commit, review the status, the staged diff summary and any tracked files that match ignore rules; stop if generated bulk dominates. Stage only relevant files, and name the hypothesis in the message, for example `autoscilab: test truncation hypothesis (H2)`.

A commit cannot contain its own hash. Report hashes in the final Response, or pass one to the writer as `iteration_commit` in a later `analysis` or `correction` entry.
