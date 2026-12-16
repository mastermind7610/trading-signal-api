# Quantitative engineering audit

**Date:** 2026-12-14. **Scope:** `main` at `6b0d858` plus the uncommitted
forward-test readiness work. The strategy is frozen at
`5299752e3f6bf9d989d2b12a239a95697b1a2a5f`.

The working tree already contained the readiness CLI, its tests, this
audit and the [readiness notes](FORWARD_TEST_READINESS.md). The review
below distinguishes earlier descriptive calculations from results in
[METRICS.md](../METRICS.md). The earlier calculations used tuning data and
were not independently reproduced in this review. No holdout was rerun.

The December 14 read-only checks found local and remote `main` at
`6b0d858`. The [December 8 run](https://github.com/mastermind7610/trading-signal-api/actions/runs/48063467965)
reports successful test and deploy jobs. The Container App reported a
running image tagged with that commit and its public health endpoint
returned version 1.3.0. These checks cover the committed version only.
The December 12 observations in the readiness notes are historical.

## Architecture and evidence

The API, daily writer and offline research share calculations. They use
different inputs and clocks, which matters when comparing their output.

| Path | What exists | Review finding |
| --- | --- | --- |
| [API](../main.py) | FastAPI, API-key dependencies, Pydantic contracts and thin handlers. | The public API description still mentions RSI and MACD checks and the [example](../schemas/signal.py) shows a retired veto. Only a falling MA50 can veto a BUY. |
| [Signals](../services/signal.py) | A trailing 20/50 comparison, five-bar MA50 slope and 20-return volatility. | 55 closes are needed for the slope. The API may use an unfinished bar or fall back to an older complete row. The daily writer uses the prior completed row only. |
| [Sizing](../services/decisions.py) | BUY maps confidence linearly to a 0–10% target. SELL and HOLD go to cash. | A 2% average gap at 1% daily volatility gives strength 2 and confidence 0.80, hence a 6.67% target. That score measures separation, not the chance of an up move. Each symbol has its own account. There is no shared capital constraint or portfolio optimizer. |
| [Replay](../services/backtest.py) | Legacy flat fees or explicit USD component costs. | Both drop incomplete rows. Historical replay assumes sorted, unique, usable prices. The [HTTP endpoint](../routes/backtest.py) accepts a USD declaration without the daily CLI's independent instrument-currency check. |
| [Ledger](../pipeline/daily.py) | Each run resumes from the latest stored date. A new account starts on the last available bar. | An internal gap in the downloaded bars can be skipped permanently. Independently check actual dates even for a successful job. |
| [Research](../services/probability.py) | Five-session labels and training-only deciles stay outside sizing. | Window truncation precedes labeling. A missing future close could still compare as false and become a down label. Future experiments should reject invalid endpoints and verify the artifact's stored input hashes in the [holdout loader](../research/probability.py). Preserve the existing results. |

The recorded bare crossover's median paired Sharpe differences were
−0.2492 in tuning and −0.2862 in the holdout, with only one holdout win
in ten. The latter tested a different variant from the registered one.
The universe contains survivors and the confidence scale was designed
on overlapping dates. The five-day model's pooled mean squared probability
error, `mean((p − y)²)`, was 0.24821008 versus 0.24758739 for the
training base rate. Lower is better. The spaced sample also lost.
Adjacent five-day returns overlap by four days, and the symbols co-move.
The 12,490 pooled rows therefore provide far less independent evidence
than the raw count suggests. Neither study demonstrates an edge.

## Findings

| Area | Finding | Severity | Status |
| --- | --- | --- | --- |
| Readiness validator | An honestly written ledger failed on every symbol after one ex-dividend date, because price levels were compared across downloads. | High | Fixed |
| Corporate actions | The component ledger carries shares through re-adjusted prices. Dividends on held shares are not credited, and a split would not be applied. | High | Frozen; now detected and reported |
| Benchmark definition | Marking the benchmark with a fresh adjusted download would credit its dividends but not the strategy's. | Medium | Decision needed |
| Statistical power | The registered rule passed in 2 of 19 historical six-month blocks for a strategy that trailed buy-and-hold on average. | Medium | Disclose; roadmap item 1 |
| Fixed fees | Small fills can make fixed fees material. The actual amounts remain unknown. | Medium | Broker config pending |
| Deployment | A successful push build can update both app and job. The prior shallow test checkout could silently skip the freeze check. | Medium | Workflow change pending CI |
| Persistence | A unique key guards individual writes. No independent evidence archive or backup was verified. | Medium | Export recommended |
| Look-ahead | Signals use trailing inputs and fill next open. Revised source data and incomplete rows can still change results. | Medium | Retain dated inputs |
| Data leakage | The label builder truncates before labeling. The historical holdout overlaps earlier design work. | Medium | New evaluation data needed |

## Corporate actions and the component ledger

The daily job downloads two years of split- and dividend-adjusted bars every
morning. Yahoo Finance adjusts backward. After an ex-dividend date for a
dividend `D`, every earlier price is multiplied by `f = 1 - D / P`, where `P`
is the close before the ex-date. A k-for-1 split multiplies earlier prices by
`1/k`. The same session's close therefore has different values in downloads
made before and after the event.

**Legacy accounting is unaffected.** It compounds returns computed within one
download, and the ratio of two prices from one download does not change when
both are multiplied by `f`. On an ex-date, its overnight return compares the
open with the adjusted previous close, which is a total return.

**Component accounting carries a share count** from one run to the next and
marks it at each close: `equity = cash + shares × close`. Those shares were
bought in the units of an earlier download.

- After an ex-date, the frozen code marks them at a close that has dropped
  by about `D`, and credits no cash dividend. Example with illustrative
  numbers: `P = $600` and `D = $1.80` give `f = 0.997`. A 10% position in a
  $10,000 account is 1.667 shares, so $3.00, or 0.03% of equity, is lost.
- After a k-for-1 split, the held position is marked at `1/k` of its value.
  At the maximum 10% target, a 2-for-1 split cuts marked equity by about 5%
  in one day. The target does not change, so no rebalance repairs the share
  count, and the loss stays in the account.
- Daily returns depend on run timing. A catch-up run that spans an ex-date
  reads those sessions from one download, so the drop is recorded on a
  different day than daily runs would record it. The `run_daily` docstring's
  claim that a catch-up equals running every day holds for legacy accounting
  only.

The frozen code cannot change during the test, so the remedies are detection,
disclosure and a pre-registered rule. The validator now reports every
rescaling between consecutive component entries and fails a split-sized
rescaling while shares are held.

### Effect on the benchmark comparison

The pre-registration builds the benchmark "with the same dates and adjusted
prices" and marks it at each close. If those prices come from one download
made after June 30, the benchmark is marked in total-return units and its
dividends are credited, while the strategy's are not.

Adding a constant daily return `δ` raises an annualized Sharpe ratio by
`δ√252 / σ_d`, which equals the annual yield divided by annual volatility.
An illustrative 1.2% constant annual increment at 16% volatility adds
about 0.075. Actual dividends are discrete and exposure varies, so this
example cannot quantify the bias. Sharpe is invariant to multiplying every
net return by the same positive constant. Fixed fees and intermittent
exposure break that simple scaling argument.

The registration requires the same adjusted prices and dates for both
accounts. Document how each dated price vintage will be retained and
matched before activation. Do not silently substitute a later download,
credit a synthetic dividend or repair the frozen ledger. A rescaling factor
cannot distinguish a split from a revision on its own. Check the event
independently even when the strategy was in cash, since the benchmark can
still hold shares. If comparable values cannot be established, treat the
evaluation as inconclusive under the incomplete-evidence rule.

## Statistical validity

### Noise in a six-month Sharpe ratio

For `T` independent Gaussian daily returns, the standard error of a Sharpe ratio is
about `√((1 + SR²/2) / T)` per day (Lo, 2002). Annualized with `√252` and
`T = 123` scheduled sessions, it is `√(252/123) ≈ 1.43` when the Sharpe ratio is small.

The rule uses paired differences. With return correlation `ρ` between the
strategy and its benchmark, the variance of the difference is about
`(2 - 2ρ) / T` (Jobson and Korkie, 1981, with Memmel's 2003 correction,
dropping small terms). At `ρ = 0.6` the annualized standard error is about
1.28. *Descriptive:* across 19 historical six-month blocks, the per-symbol
standard deviation of the paired difference was 0.80 to 1.41.

### What the success rule measures

With four values, at least three strictly positive differences force the
median above zero: the second- and third-smallest are both positive. The
median condition is therefore implied, and the rule reduces to at least three
strict wins of four.

Keep both registered checks. Under independent symmetric differences with
no ties, a pass has probability `P(Binomial(4, ½) ≥ 3) = 5/16 ≈ 31%`.
That illustration counts four ways to win three and one way to win all
four. It is not a p-value for these correlated symbols. Their joint
distribution determines the actual probability. *Descriptive:* the
paired differences of the four symbols correlated between 0.33 and 0.64.

*Descriptive calibration:* the frozen strategy (crossover plus falling-trend
veto), the research engine's flat 0.1% accounting, and 19 consecutive
124-session blocks of the tuning window, 2012-02-08 to 2021-06-18. The
holdout window was not read.

| Measure | Result |
| --- | --- |
| Blocks passing the registered rule | 2 of 19 (exact 95% interval 1.3% to 33%) |
| Mean paired Sharpe difference per block, by symbol | −0.59 to −0.74 |
| Symbol-blocks with zero strategy return every day | 0 of 76 |

A pass in July would be weak evidence of an edge, and a fail would not prove
there is none. The pre-registration already says the test cannot establish
an edge; these numbers say how little a pass would add.

### Which strategy the prior describes

The holdout tested the bare crossover. The frozen strategy also keeps the
falling-trend BUY veto. In tuning, the veto blocked 0.5% of BUY days and
changed the median paired difference by −0.0061, so the difference is small.
The pre-registration cites the holdout as the prior expectation and should
disclose it.

## Transaction costs and sizing

The per-fill model in `services/costs.py` has four components:

- **Commission:** the larger of the minimum and the per-order fee plus the
  per-share fee times shares, capped at a fixed USD maximum. A broker cap
  stated as a percentage of trade value cannot be represented exactly.
- **Spread:** half-spread basis points times notional, per side.
- **Slippage:** `notional × k × σ × √(notional / reference)`, a square-root
  impact proxy. The reference is a fixed notional, not average daily volume,
  so it is not a liquidity estimate.
- **FX:** basis points per conversion for CAD accounts. There is no CAD/USD
  mark-to-market.

The validator requires every field explicitly, and no fee is inferred.

Confidence rounds to 0.01, so a BUY target moves in steps of
`0.10 × 0.01 / 0.45 ≈ 0.22%` of equity. Any 0.01 change in confidence during
a BUY regime is a fill. *Descriptive*, from the same calibration run:

| Symbol | Fills per year | Median fill, share of equity | Fills under 1% of equity | Days in cash |
| --- | ---: | ---: | ---: | ---: |
| SPY | 98.4 | 0.45% | 82.5% | 24.8% |
| AAPL | 83.7 | 0.66% | 80.3% | 34.7% |
| MSFT | 108.1 | 0.45% | 86.7% | 26.5% |
| NVDA | 102.8 | 0.45% | 85.0% | 29.3% |

The annual drag of a fixed per-order fee is about
`fills per year × fee / equity`. At $10,000 of equity, each $1 of per-order
fee costs 0.84% to 1.08% of equity a year. The bare crossover's median tuning
return was +6.45% over about ten years, roughly 0.6% a year after the flat
cost. A fixed fee near $0.60 per order would roughly offset that return at
this equity. The drag scales with `1 / equity`, so with fixed fees the
forward result depends on account size; read it with the actual config.

## Accounting, signals and look-ahead

- **Timing:** the signal uses closes through day t, fills at the next open,
  and marks at that day's close. The backtest, ledger and research engine
  agree. The completed-bar filter compares exchange-timezone dates, and the
  06:00 UTC job runs after midnight in New York all year.
- **Features** are trailing windows. The daily run passes a one-row frame to
  the signal, so an incomplete row yields HOLD instead of an older signal.
- **Slippage volatility** is the signal day's 20-day volatility, known at that
  close. The backtest's hypothetical exit uses the second-to-last row.
- **Adjusted history.** A common positive scale factor cancels in MA
  comparisons, slopes, percentage returns and standardized gaps. Per-share
  commissions still depend on the price level, and revisions that vary
  within a lookback can change decisions. Preserve the actual input vintage.
- **Legacy accounting** resets the weight to the target at each close, an
  implicit free rebalance. Its weight error is about `w(1 − w)r` per day:
  0.09 percentage points for a 10% weight and a 1% move.
- **Component accounting** carries cash and shares and rebalances only when
  the target changes. Its affordability bisection halves the interval 64
  times. For fixed price and volatility the required cash is monotone in
  notional, even at commission minima and caps. Floating-point precision
  limits the achievable accuracy.
- **Why the engines differ.** With zero costs and a constant 10% target,
  consider two sessions with no overnight gaps and prices 100 → 50 → 100.
  Legacy returns compound to `0.95 × 1.10 − 1 = 4.5%` because the model
  restores the target for free. Constant shares recover exactly to their
  starting value. The July report must use the actual component ledger.
- **Replay.** The validator reruns the frozen `make_decision` and `apply_day`
  on recorded inputs. The follow-up review added independent checks of
  fill volatility after 21 contiguous prior closes and the recorded decision
  after 55. A short export leaves early signals unverified.

## Persistence and deployment

- **MongoDB:** a unique `(symbol, trade_date)` index is created on the first
  write, and a duplicate-key race becomes an out-of-order error. A catch-up
  computes every day before writing; a storage failure mid-write leaves a
  valid prefix that the next run continues. A document with an unknown field
  raises `TypeError` on decoding, which the command line does not catch, so a
  hand-edited document would stop the run before later symbols.
- **Evidence durability:** the database backup policy was not verified. Export the
  ledger read-only after each run, with a hash, to storage outside the
  database. The validator consumes that export.
- **Freeze enforcement.** The workflow change fetches full history for
  tests. The guard now fails in GitHub Actions if the comparison cannot run.
  The deploy job depends on tests, but can still warn and succeed when
  the scheduled job is absent. Verify app and job separately. Neither this
  test nor a matching tag proves that all prior executions used that code.
- **Runtime:** `requirements.txt` and the Python base image are not in the
  frozen list, although a pandas upgrade could change rolling or
  percentage-change results. The local virtual environment runs Python
  3.12.10, while CI and the image use 3.13; CI is the authoritative run.
- **Activation order:** set the cost config after the 2026-12-31 legacy entry
  exists for all four symbols, and before the Tuesday 2027-01-05 06:00 UTC
  run that records January 4. If the Friday January 1 run failed with the
  config already set, the Tuesday catch-up would record December 31 in
  component mode and invalidate the test. Before setting the config, run the
  validator and confirm that no symbol reports a missing previous legacy
  entry. Run it again after the Tuesday run. A pre-start BLOCKED is expected.
- **Currency check:** with the config set, each run first asks Yahoo Finance
  for every symbol's currency. A transient failure stops the whole run, and
  the next run catches up, with the dividend timing effect described above.

## Validator changes made on 2026-12-14

- Bars are compared as open-to-close and overnight ratios within 0.1 basis
  point, instead of price levels within 1e-9.
- Each component entry's previous close is compared with the previous
  entry's recorded close, and every rescaling is reported. A split-sized
  rescaling while shares are held fails.
- Opening shares are checked against the first component entry's previous
  close, the value the frozen start uses.
- The Git comparison ignores external diff drivers and text conversion.
- Command-line tests stub the Git check, so they no longer depend on this
  checkout's state.
- End-to-end tests drive the frozen `run_daily` one morning at a time and
  validate MongoDB-document and API-shaped exports through the command line.
  They cover a clean run, a dividend, a split, a rescaling while in cash, a
  missing first session and the tolerance boundaries.
- The additional checks reject unexpected in-window bars, impossible
  confidence values and inconsistent targets at the legacy transition.
  Replay takes the stored target directly. The validator disables lazy Git
  downloads and omits raw Git diagnostics and invalid evidence keys.
- A freeze test fails on changed files. An unavailable comparison blocks
  the CLI, skips the local test and fails the GitHub Actions test.

## Decisions needed before activation

1. **Benchmark prices.** Specify the evidence archive for the same prices
   used by both accounts, including prior-close volatility on no-fill days.
2. **Splits.** Review event handling before activation. Any change to
   accounting or evaluation requires a replacement registration.
3. **Frozen environment.** Record dependency versions and image digests.
   Log permitted changes with commit and reason under the existing rules.
4. **Broker costs:** supply the actual broker-derived config. Nothing here
   proposes rates.
5. **Prior:** disclose that the forward-tested strategy keeps the
   falling-trend veto, unlike the holdout-tested variant.
6. **Operations.** Review the pending CI guard and rehearse an evidence
   export. Log permitted commits when hashes exist. No hash is assigned
   to working-tree edits.

## Research roadmap

The items are ordered by how much each improves the interpretation of
results already planned. Each research item needs its own pre-registration,
seeded randomness, results written once with input hashes, and offline tests
on small hand-checkable cases.

1. **Paired evaluation and risk analytics.** Review the new
   [offline evaluator](FORWARD_TEST_ANALYTICS.md) and rehearse the evidence export.
   For each account compute `r[t] = equity[t] / equity[t−1] − 1` from its
   opening state, then `Sharpe = √252 × mean(r) / sample_std(r)` at full
   precision. Report undefined ratios as inconclusive. Compare paired
   differences using both registered criteria, with no hypothetical exit.
   Keep drawdown, downside risk, annualized volatility, turnover and actual
   costs in a separate diagnostic table. Test with hand-computed paths.
2. **Bootstrap confidence intervals.** Resample the same contiguous date
   blocks for both accounts and all four symbols together. Recompute the
   paired differences and their median in every draw. Report a descriptive
   95% interval, block-length sensitivity and the fraction of draws with
   undefined Sharpe. Short samples and dependence limit precision.
3. **Monte Carlo power study.** How often does the registered rule pass for a
   strategy with no timing skill, and for one with a given edge? Resample
   blocks of joint daily overnight and intraday returns for the four symbols
   from the tuning window, which keeps cross-correlation and volatility
   clustering. Rebuild price paths, because the signal depends on the path,
   then run the frozen signal and component accounting. Use a placebo with
   the same exposure and turnover but random timing as the null. Report the
   pass probability under the null and under edges of chosen sizes, and the
   chance of an undefined Sharpe. Record the random seed and number of
   paths. Compare several block lengths fixed before inspecting results.
4. **Regime diagnostics.** Begin with causal labels: trailing 20-day
   volatility terciles and a trailing 200-day trend flag, with thresholds fit
   on training data only. Then try a Gaussian hidden Markov model, using only
   filtered probabilities; smoothed probabilities use future data. Use the
   labels to explain where the strategy loses before designing any
   regime-switching rule.
5. **Momentum and mean reversion.** In a separate research module, test a
   no-trade band on a copy of the existing
   crossover, which trades only when the target and the current weight
   differ by more than a set amount, because it attacks fee drag directly.
   Compare volatility-targeted time-series momentum with a short-horizon
   reversal hypothesis using a trailing price z-score. Match exposure
   limits, next-open execution and costs. The 2021–2026 holdout
   is spent for this family, so each study needs evaluation data no earlier
   study touched. Count every variant tried, and report a deflated Sharpe
   ratio (Bailey and López de Prado, 2014) or White's reality check (2000).
6. **Machine learning and calibration.** Use purged,
   embargoed walk-forward validation (López de Prado, 2018), strictly causal
   features, and the training base rate and the frozen crossover as
   baselines. Score probabilities by Brier score and calibration, and trades
   net of costs. Begin with regularized logistic regression: three null
   results argue for small models and strict accounting of trials.
   Fit calibration only on past validation folds, then compare reliability
   and Brier scores on untouched dates. Leave API confidence unchanged.
7. **Portfolio optimization.** Build a separate shared cash account with
   a common capital budget. Compare equal weights against long-only
   minimum variance using trailing covariance shrunk toward its diagonal.
   Cap concentration and turnover, include execution costs, and score
   realized risk and drawdown out of sample. Keep this experiment apart
   from the four independent registered accounts.
8. **AGENT_LAB integration.** Start with a versioned, read-only report
   containing the cutoff, input hashes, code version, per-symbol checks
   and unresolved evidence. Test that the agent preserves BLOCKED and
   FAIL, cites its inputs and cannot submit orders. Run research jobs in a
   sandbox without MongoDB write credentials or Azure and GitHub deployment
   rights, never let agents edit frozen files, and require human approval
   for any pre-registration. Include agent-generated trials in the same
   experiment log and multiple-testing correction.

### Milestones and acceptance tests

The order below keeps research decisions separate from the registered
test. The existing tuning window is suitable for development. The recorded
holdout is spent. Preserve it and the forward window from model selection.

| Milestone | Deliverable | Check before proceeding |
| --- | --- | --- |
| 0. Evidence rehearsal | A read-only export with a manifest of UTC capture times, run IDs, code and image digests, input hashes, independent calendar, opening rows and prior signal logs. Obtain the actual cost schedule separately. | Reproduce all four accounts, including a no-fill start. Missing, duplicated or altered evidence must block or fail. Resolve price-vintage comparability before considering activation. |
| 1. Bootstrap intervals | A seeded, paired moving-block bootstrap of the aligned eight-column return panel. Predefine block lengths and truncation, then report the 2.5th and 97.5th percentiles and undefined fraction. | Identical nonconstant paths must give zero paired difference in every defined draw. Shared indices must preserve simultaneous shocks. |
| 2. Monte Carlo | A versioned experiment comparing no-skill and injected-effect scenarios, with replays and estimated pass frequencies. | Record the simulation error `sqrt(p × (1 − p) / paths)`, flag undefined paths and verify repeated seeds reproduce results. Match exposure, costs and timing constraints for placebo trades. |
| 3. Market regimes | A timestamped feature table with training-only thresholds and out-of-sample risk and turnover by regime. | Appending later prices must leave all earlier labels unchanged. Publish observation counts and uncertainty before interpreting sparse regimes. |
| 4. Strategy alternatives | Cost-matched no-trade bands, trend and reversal baselines, all logged before comparison. | Confirm next-open fills, equal capital and exposure caps. Account for every variant tried and reserve a fresh untouched evaluation window. |
| 5. Probability calibration | Walk-forward logistic regression and a calibration report for five-session probabilities. | Purge training labels that end on or after the next evaluation boundary. Fit preprocessing and calibration on past folds only. Compare held-out Brier score and reliability against the training base rate. |
| 6. AGENT_LAB | A read-only adapter for versioned JSON plus the evidence manifest. Start with local fixtures and no credentials. | Reject unknown versions or changed hashes. Test that a rehearsal, BLOCKED, FAIL or INCONCLUSIVE result cannot become a recommendation or successful run. No order, deployment, write or activation tools. |

The first milestone is operational. The remaining studies can explain
uncertainty or motivate future registrations. None adds a criterion to the
current median and strict-win rule.
