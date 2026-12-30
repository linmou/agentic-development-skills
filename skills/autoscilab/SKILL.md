---
name: autoscilab
description: >
  Run hypothesis-driven experiment loops that end in recorded knowledge: rival hypotheses,
  predictions committed before each run, experiments chosen where the rivals disagree, verdicts
  tied to evidence, and findings carried into later runs. Use when the user asks for automatic
  or autonomous experiments, hypothesis testing, comparing conditions or ablations, improving a
  prompt, model or method against a metric, or recovering a governing law, causal structure or
  other mechanism from a simulator, instrument or assay.
metadata:
  requires: experiment-log-writer@^1.1.0
---

# AutoSciLab

Intent: answer a research question by testing rival explanations against each other, and leave a record from which another person or agent can see what was learned, on what evidence, and what is still open.

## Who owns what

- **Caller** (the user or a calling skill): the question, and the experiment environment it needs, such as dataset, rubric, baseline, metric, run command and budget.
- **This skill**: hypotheses, experiment choice, runs, verdicts, the knowledge record, the worktree and commits.
- **`$experiment-log-writer`**: every edit to `experiment_log.md`.

## Kinds of experiment

All kinds run the same loop. The kind sets how a hypothesis is written and how a result is judged.

| Kind | Question | A hypothesis is | Judged by |
| --- | --- | --- | --- |
| **Comparison** | Does X cause or change Y? | A cause plus the difference it predicts between conditions | The caller's metric across conditions |
| **Improvement** | How do we reach a better score? | A cause of the current failures plus the gain expected from fixing it | The caller's metric against the best version so far |
| **Model-based** | What law or structure governs the system? | An executable model with free parameters | The bundled engine |

Use model-based when inputs can be declared with ranges or levels, every output is a number, and the answer is a formula or structure. Then read [references/model-based.md](references/model-based.md), which says how the engine carries out steps 1, 2, 4 and 5. One question may move between kinds; record the move and its reason in the log.

## Setup

1. Establish the question, the evaluation signal, how to run one experiment, the budget (runs, time, cost, GPU use) and `experiment_root`. Take them from the request and the repository; ask once, together, for whatever essential fact remains. Missing caller-owned material is reported as `needs_input`, never made up.
2. Prepare the worktree and experiment directory as described in [references/workspace-and-git.md](references/workspace-and-git.md), using a descriptive slug for the directory (`YYYY-MM-DD-<slug>`) and branch (`exp/<slug>`) that names what is being tested.
3. Read `<experiment_root>/knowledge.md`, including versions on unmerged branches ("Findings on other branches" in the same reference). Findings whose scope covers this question are the starting point: build on them or test them, and cite their IDs. If there is no `knowledge.md`, read the repository's existing experiment logs, plans and notes, and seed the file with the findings that bear on this question, each citing its source and the data split it used.
4. For noisy outcomes, such as LLM output or training runs, make the first pass of the loop a pilot that repeats the baseline. It needs only one hypothesis: "identical runs differ by less than the smallest difference that matters". Like every run, it is planned, committed, logged and counted against the budget. Skip it when recorded runs under the same conditions already show the variation, and cite them.

**Done when:** the experiment directory exists and you can state the question, the metric, the budget and the smallest difference that would matter.

## Loop

Repeat until the question is answered, the target is reached, or the budget is spent.

### 1. Hypothesize

Write at least two rival hypotheses that would explain the same outcome in different ways. "The difference is noise" is a valid rival. For each, state the cause, the prediction, and the observation that would reject it. Ground them in the evidence so far: for improvement, read the actual failures before naming a cause.

### 2. Design

Choose the cheapest run for which the rivals predict different results. Change one factor, or use a design that separates several, and set the repeats from the noise seen in the pilot. If every rival predicts the same result, redesign.

Fix these before the run:

- **Unit of analysis:** the independent case, such as an episode, task or block. Repeats and judges of one case are averaged into that case, and related cases, such as several episodes of one task, are kept together. More repeats never stand in for more cases.
- **Contrast:** run every condition on the same cases and compare them case by case, with an interval over cases.
- **Size and rule:** the number of cases needed to detect the smallest difference that matters, and the result that will count as support, rejection or neither. With too few cases, plan a descriptive result and expect `uncertain`.
- **Check of the change:** a measure showing that the condition really took effect, separate from the outcome.

### 3. Record the plan

Call `$experiment-log-writer` with a `plan` entry holding the hypotheses as `preregistered`, the design and the planned commands. Commit it before running, so git shows that the predictions came first.

### 4. Run

Run the smallest version that exercises the whole path, then the full experiment. Keep raw outputs with their inputs and configuration under `runs/<run-id>/`. Keep shell commands simple and put real logic in tested code. A failed run is evidence: record it, and change a configuration only as a new, logged run.

### 5. Judge

First confirm that the change took effect; if it did not, the run says nothing about the hypothesis. Then apply the committed rule and give every hypothesis tested one verdict, citing run IDs:

| Verdict | Meaning | Writer `decision` |
| --- | --- | --- |
| `validated` | Its prediction held where a rival's failed, and the interval over cases excludes no difference | `support` |
| `falsified` | Its rejection observation occurred | `reject` |
| `uncertain` | The evidence does not separate it from a rival | `inconclusive` |

An explanation that first appears after seeing the results is `post-hoc` and stays `uncertain` until a new run tests it.

### 6. Learn

1. Call the writer with an `iteration` entry, including failed and partial runs. Its `hypothesis_id` is the main hypothesis tested; add one `results` record for each rival the run informs.
2. When understanding changed, append a finding to `knowledge.md` as described below.
3. Run the relevant validation commands and commit the iteration.
4. Choose the next step from what is now most uncertain.

**Done when (each pass):** the writer returned `written`, every hypothesis tested has a verdict with run IDs, and the iteration is committed.

## Knowledge record

`<experiment_root>/knowledge.md` is what later runs read first. Create it from [assets/knowledge-template.md](assets/knowledge-template.md).

- Add a finding when a hypothesis is validated or falsified, or when an unresolved result would change what someone does next. Run-by-run detail stays in the log.
- State the claim as understanding ("long inputs fail because the instruction is truncated"), with the scope in which it was tested. Claim a cause only when the design separated it from the alternatives; otherwise claim the observed effect and list the cause as an open question.
- Existing findings stay as written. New evidence gets a new finding that names the one it `supports`, `narrows` or `overturns`.
- A finding cites the log entries and run IDs behind it. Without them it is an open question.

## Writing the log

Read `references/call-contract.md` (version 1.1) in the `experiment-log-writer` skill before the first call, and pass the experiment directory's `experiment_log.md` as `log_path` every time. Examples are in [references/calls/experiment-log-writer/](references/calls/experiment-log-writer/).

Act on the returned `status`:

- `written`: after a `plan`, keep `hypothesis_ids` for later `iteration` entries.
- `needs_input`: nothing was written. Get the facts in `missing` from the run, the user or recorded evidence, and call again before committing.
- `error`: nothing was written. Report `errors` and stop.

Fix a mistake in an earlier entry with a `correction` entry.

## Resuming

After an interruption, read `experiment_log.md`, `knowledge.md` and the git log. A plan without an iteration entry is the open work; check `runs/` for its outputs before running it again. Results still waiting for judges or measurements stay open until they arrive.

## Finish

1. Check that every planned hypothesis has a verdict and that every finding's evidence can be opened.
2. Add an `analysis` entry with the answer, the remaining open questions and the next directions, and commit it.
3. Check that every artifact you will list exists and that the Response fits [contract.json](contract.json).
4. Return the Response, and name the branch that must be merged for the findings to reach `main`. Lead with what is now understood, then the evidence, the limits and the open questions. If a version was selected on the same data used to score it, say that its score is optimistic.
