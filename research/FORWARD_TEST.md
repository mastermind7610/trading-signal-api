# Paper-trading forward test: pre-registration draft

**Status: draft; not yet active.** The intended test starts on 2027-01-01 and
is evaluated on 2027-07-01. The broker's actual cost assumptions have not yet
been supplied or enabled. Finalize and record them before the test starts;
do not infer them from this document.

## Frozen strategy and universe

The strategy is frozen at Git commit
`5299752e3f6bf9d989d2b12a239a95697b1a2a5f`. The test symbols are **SPY,
AAPL, MSFT, and NVDA**, the four symbols documented for the scheduled daily
job. Each symbol has its own paper account. The system places no live orders.

At that commit, the daily pipeline uses adjusted daily price bars. The
previous completed bar's close supplies the signal, which is acted on at the
next bar's open:

- Compute the 20- and 50-day simple moving averages of close. BUY when MA20
  is above MA50, SELL when it is below, and HOLD when they are equal. This is
  a comparison of the averages each day, not a requirement that they crossed
  on that day.
- Downgrade a BUY to HOLD if MA50 has fallen by more than 1% over five bars:
  `(MA50[t] - MA50[t-5]) / MA50[t-5] < -0.01`. RSI and MACD do not veto
  trades. Missing required features, a zero MA50, or non-finite confidence
  follow the frozen code's HOLD fallback.
- The crossover strength is the absolute MA gap divided by the absolute MA50,
  then by the 20-day standard deviation of daily returns. Confidence is
  `round(0.5 + 0.45 * min(strength / 3, 1), 2)`. With zero volatility, a
  nonzero gap gets maximum confidence and a zero gap gets the minimum. This
  is a heuristic strength score, not a calibrated probability.
- For BUY, target `round(clamp((confidence - 0.5) / 0.45 * 0.10, 0, 0.10), 4)`
  of account equity. SELL and HOLD target zero: the account is long-only and
  otherwise holds cash. The component ledger trades when the target changes,
  carries cash and shares between days, and marks them at each close.

The implementation at the frozen commit, including its data cleaning and
fallbacks, is authoritative. Relevant code is
[`signal.py`](../services/signal.py), [`features.py`](../services/features.py),
[`decisions.py`](../services/decisions.py), and
[`daily.py`](../pipeline/daily.py).

## Start, costs, and validity

The intended window is **2027-01-01 through 2027-06-30**, inclusive, using
completed bars. January 1 is a US market holiday; the first eligible session
is the first available subsequent session. Evaluation is on **2027-07-01**,
using the latest completed bar on or before June 30, never a July 1 bar.

Before 2027-01-01, select and record the real broker-derived cost config. The
numerical config remains **to be supplied before activation**. Bring each
legacy ledger up to the last completed session before the test, then enable
`components_v1` for all four symbols after that session has been recorded and
before processing the first eligible test session. This ordering prevents a
scheduled run or catch-up from placing the start marker on a pre-test day.
Use the same config throughout the test; the effective snapshot in each ledger
entry is the audit record. Costs are
USD commission, bid-ask spread, slippage, and FX conversion, calculated for
each fill by [`fill_costs`](../services/costs.py). FX is a per-conversion fee
only: returns are USD-denominated and exclude CAD/USD exchange-rate gains or
losses. All symbols must pass the pipeline's USD instrument-currency check.

For each symbol, the first eligible session must have
`cost_model = components_v1` and `component_mode_started = true`. Verify and
retain the daily-job execution records alongside the ledger to show that the
config was active and entries were produced prospectively; a ledger trade
date alone does not establish when an entry was written. Legacy entries are
not test returns. If activation is late, the marker is missing, a symbol or
bar is missing, or costs change, do not silently move the start, backfill a
supposed forward result, substitute another symbol, or declare success. Mark
the test incomplete and pre-register any replacement test before it starts.

Existing positions may carry into component mode from the last legacy close.
For each symbol, use that immediately preceding close's account equity as
the starting value, and include only component-mode daily returns in the
window. Record the opening cash, position value, and shares inferred at the
transition. Earlier legacy costs and returns are outside the test; an inherited
position does not pay a new hypothetical entry cost. If a symbol instead has
a new paper account, use its configured starting USD equity and zero shares.
This carry-in treatment differs from the benchmark's paid initial purchase
below and must be disclosed with the results.

## Benchmark and metrics

For each symbol, construct a separate, 100%-target buy-and-hold paper account
with the same starting USD equity and the same dates and adjusted prices. It
starts in cash, buys at the first test session's open using the frozen
`components_v1` config and volatility known at the preceding close, and is
capped to the affordable amount after entry costs. Hold the resulting shares
and cash without rebalancing, and mark them at each subsequent close. Charge
the same commission, spread, slippage, and applicable FX conversion on the
entry. Report **mark-to-market** value at the final close for both accounts;
do not charge a hypothetical exit to either. This is a cost-inclusive entry
benchmark, not the cost-free buy-and-hold figure from the legacy API.

Report, for each symbol and as the median across all four symbols:

1. Strategy net return and cost-inclusive buy-and-hold net return, each equal
   to final marked equity divided by starting equity minus one; also report
   their paired difference per symbol and its median. These net-return figures
   are descriptive metrics, not success criteria.
2. Strategy and buy-and-hold Sharpe ratios from their respective daily net
   equity returns, using a zero risk-free rate, sample standard deviation,
   and annualization by `sqrt(252)`. The first daily return uses the stated
   starting equity as its denominator. If a ratio has insufficient observations
   or zero return variance, report it as undefined rather than inventing a
   number. Also report the paired Sharpe difference (strategy minus
   buy-and-hold) for each symbol and the median of those four differences.

Report actual dates, opening states, effective cost assumptions, component
cost totals, missing data, and any operational interruptions with the results.
Use all four pre-specified symbols; do not drop unfavorable or unavailable
symbols. If the required data are incomplete, the success rule is not met and
the evaluation is inconclusive.

## Success rule and prior expectation

Success requires **both** (1) the median of the four per-symbol paired Sharpe
differences (strategy minus buy-and-hold) to be strictly positive, and (2) the
strategy's Sharpe to be strictly higher than its own buy-and-hold Sharpe on at
least **three of the four symbols**. Ties are not wins. For four values, the
median is the average of the middle two. If any required Sharpe is undefined,
the success rule cannot be evaluated and the result is inconclusive. Net
returns and their paired differences are reported, but are not success
criteria. Sharpe is used because the strategy targets 0–10% exposure while
buy-and-hold is fully invested, so raw returns largely reflect market direction.

The four symbols are highly correlated, and six months is short, so this test
can show the strategy fails but cannot establish an edge.

The expectation is **no edge**: [`METRICS.md`](../METRICS.md) records no edge
in the ablation tuning window, no edge in its holdout, and a directional
probability model that failed to beat its base-rate benchmark. These are
three null findings, not three independent studies or proof that no edge can
exist.

## No changes during the test

For this test, the following entire files are frozen at the strategy commit:

- [`services/signal.py`](../services/signal.py),
  [`services/features.py`](../services/features.py),
  [`services/decisions.py`](../services/decisions.py), and
  [`services/costs.py`](../services/costs.py): signals, features, sizing, and
  per-fill costs.
- [`services/data.py`](../services/data.py) and
  [`pipeline/cli.py`](../pipeline/cli.py): price retrieval, completed-bar
  selection, cost configuration, and dispatch.
- [`pipeline/daily.py`](../pipeline/daily.py),
  [`pipeline/ledger.py`](../pipeline/ledger.py),
  [`pipeline/repository.py`](../pipeline/repository.py), and
  [`pipeline/mongo_repository.py`](../pipeline/mongo_repository.py): signal
  timing, fills, account state, and persisted ledger entries.
- [`services/backtest.py`](../services/backtest.py): the referenced cost
  defaults and the existing component benchmark and Sharpe implementation.

Any change to a frozen file, or any change elsewhere that alters the test's
signals, sizing, fills, accounting, costs, or evaluation calculations, ends
this test and requires a new pre-registration before a new test starts. Do
not combine the two periods or change the success rule after seeing results.
Changes to other files, including infrastructure, logging, or dependency
updates, are allowed only if they do not alter those outputs; log each allowed
change below with its commit hash and a one-line reason. The commit, universe,
cost assumptions, dates, benchmark, and criteria above remain fixed.

### Allowed change log

No changes recorded.
