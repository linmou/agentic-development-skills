# Model-based experiments

Intent: carry out the loop in `SKILL.md` with the engine, when hypotheses can be written as models that predict numbers.

The engine (`<skill-root>/scripts/autoscilab_engine.py`, [cli-reference.md](cli-reference.md)) owns budget, ledger, oracle calls, parameter fitting, BIC, the bootstrap gate, disagreement scoring and the protocol audit. It holds no model of any domain: you decide what to measure first, which mechanisms to write, which loss fits the noise and which mechanism wins.

You meet the system only through `environment.json` and oracle responses. Simulator code, task metadata and answer keys stay unread even when they sit on the same disk.

## Setup

1. Use the supplied `autoscilab-env/1` spec, or write an adapter from the system's public interface, following "Writing an adapter" in [environment-spec.md](environment-spec.md). Keep the adapter in the experiment directory.
2. Run `validate-env`, then `init --workdir <experiment directory>/engine`.
3. Read [model-modules.md](model-modules.md) before writing the first hypothesis.
4. Make the initial design the first pass of the loop, with one hypothesis: "every declared input changes at least one observable", rejected by any input that changes none. Spend about 15–30 % of the budget on a baseline point plus variation of each input across its declared range.

**Done when:** every input appears in at least one contrast in `status`, or is listed in `untested_inputs` with the reason in `notes`.

## Rounds

Plan 4–6 rounds of roughly 15–25 % of the budget each. Stop when the budget is spent or one mechanism has survived discriminating experiments with `confidence ≥ τ`.

### Hypothesize (step 1)

Write at least three structurally distinct mechanisms as model modules in `engine/models/`, each consistent with the data so far and none already falsified (unless new inputs became active). Distinct means different `STRUCTURE`, not different parameter values.

When structural uncertainty is high and the user has allowed subagents, sample proposals in batches of K = 5 from independent proposers (up to K_max = 20) and run `cluster` after each batch until `converged: true`; keep one model per surviving cluster.

### Fit and choose experiments (step 2)

1. Run `fit` with the loss and noise floor your noise assumptions call for ("Choosing fit settings" in [model-modules.md](model-modules.md)). A parameter in `params_at_bounds` means the form or the bounds are wrong; fix the model and refit.
2. Run `acquire` on 1–4 regions where the hypotheses predict qualitatively different behaviour: extremes, corners, interactions, saturation regimes. In `refine` mode, target where the leading mechanism's parameters are least constrained.
3. Put the selected points and each hypothesis's predictions in the `plan` entry (step 3) and commit before observing.

### Observe (step 4)

Run `observe` on the selected points and read `prediction_checks`. A `partial` result means an oracle call failed and used budget: find the cause before trying again.

### Judge (step 5)

Run `memory`, giving every fitted hypothesis one verdict with `evidence` and `observation_ids`:

- `falsified`: its predictions missed by more than the measurement noise and case-to-case variation can explain. One noisy miss, or a miss shared by every model, is not enough.
- `validated`: its predictions held and `conf_boot` is high.
- `uncertain`: it fits well but is unstable or not yet separated from a rival.

`conf_boot` resamples points and knows nothing about matched cases or blocks. It shows how stable the model ranking is, not whether one condition beats another; for that, use the paired contrast in `SKILL.md` step 2.

Update the input classifications, and note every modelling assumption you changed and why. The verdicts then go to the log and `knowledge.md` like any other (step 6).

## Finalize

Refit the surviving candidates together, choose by survival of discriminating experiments, bootstrap stability and BIC, update `memory`, translate the winner into `target.output_format`, and run `finalize`.

If every hypothesis is falsified while budget remains, return to Hypothesize. If the budget is spent, run `finalize` with `"model": null`. This is a completed experiment with a negative result: record which mechanisms were ruled out, over what range, as findings.

**Done when:** `engine/final_result.json` has `status: "completed"` and `audit.passed: true`. A failed audit names the missing step; run it within the remaining budget and finalize again, or return `incomplete` if the budget cannot cover it.
