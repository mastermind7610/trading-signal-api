# Research results and metrics

## Summary

The strategy showed no edge over buy-and-hold in tuning or holdout. The
directional probability model did not beat the base rate. This project is a
research and paper-trading simulator, not evidence of a tradable edge.

This project is a research and paper-trading simulator, not a broker. The
results below describe the recorded studies, not evidence of an investment
edge or a claim about future performance. Sources are the frozen files under
[`research/results/`](research/results/) and the study protocol in
[`research/RESEARCH.md`](research/RESEARCH.md).

## Veto ablation: no edge over buy-and-hold

The study found no edge over buy-and-hold in either the tuning or holdout
window. It tested ten US symbols (SPY and nine large-cap stocks), using
adjusted daily bars. Tuning return days ran from 2012-02-08 through
2021-11-16; the holdout ran from 2021-11-17 through 2026-11-16.

| Window | Selected bare crossover: median Sharpe | Buy-and-hold: median Sharpe | Median paired Sharpe difference | Symbols with higher strategy Sharpe |
| --- | ---: | ---: | ---: | ---: |
| Tuning | 0.5727 | 0.89355 | -0.2492 | 0 of 10 |
| Holdout | 0.3076 | 0.79655 | -0.2862 | 1 of 10 |

The paired difference is the median of the per-symbol differences, not the
difference between the two median Sharpe ratios. The bare crossover was
selected on tuning data; it was the only strategy variant tested on the
holdout. It did not meet the pre-registered edge rule: a positive median
paired difference and wins on at least 8 of 10 symbols. No tested tuning
variant beat buy-and-hold on more than one symbol.

Four former SELL overrides were no-ops on the position: `make_decision` maps
both SELL and HOLD to cash. They have been removed; their removal could
change signal labels and reasons, but not the position being studied. The
overbought-RSI and bearish-MACD BUY vetoes were also removed for parsimony;
the falling-trend BUY veto remains. In the tuning window only, the recorded
median paired Sharpe differences from removing the overbought and bearish-MACD
vetoes from the original full strategy were +0.1070 and +0.1731, respectively.
Those comparisons were **in-sample only**: the holdout tested the selected
bare crossover, not either veto separately. They are not evidence of an
out-of-sample benefit from removing a veto.

Sources: [`tuning_summary.csv`](research/results/tuning_summary.csv),
[`tuning_overrides.csv`](research/results/tuning_overrides.csv),
[`selection.json`](research/results/selection.json), and
[`holdout.json`](research/results/holdout.json).

## Five-trading-day directional probability: no signal versus base rate

The research model groups signed crossover strength into training-window
deciles and predicts the fraction of closes higher five trading bars later.
On the holdout it scored worse than always predicting the unconditional
training base rate in both the pooled and every-fifth-eligible-day variants.
Lower Brier score is better; the recorded difference is benchmark minus model.

| Holdout sample | Training base rate | Model Brier | Base-rate Brier | Difference | Beats base rate? | Rows | Reported ESS |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| Pooled | 0.575206 | 0.24821008 | 0.24758739 | -0.00062269 | No | 12,490 | 249 |
| Non-overlapping variant | 0.570021 | 0.24732477 | 0.24666846 | -0.00065631 | No | 2,500 | 250 |

The holdout reliability table shows no consistent relationship between
signed crossover-strength decile and the observed outcome rate; it does not
prove that no relationship exists. Several predicted rates are materially
above the observed rates, notably deciles 3 and 4.

| Strength decile | Pooled predicted up | Pooled observed up | Every-fifth predicted up | Every-fifth observed up |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 54.93% | 56.67% | 53.59% | 56.76% |
| 2 | 57.48% | 56.69% | 58.32% | 58.79% |
| 3 | 59.95% | 52.22% | 59.55% | 51.79% |
| 4 | 60.24% | 52.89% | 58.32% | 52.44% |
| 5 | 57.81% | 58.60% | 57.91% | 58.62% |
| 6 | 57.36% | 53.50% | 55.44% | 55.80% |
| 7 | 57.89% | 55.38% | 57.91% | 52.71% |
| 8 | 57.52% | 56.42% | 57.91% | 56.44% |
| 9 | 56.41% | 54.47% | 56.67% | 58.76% |
| 10 | 55.59% | 56.15% | 54.41% | 55.74% |

Consecutive pooled labels share four forward days, and the symbols are
correlated. Treating the pooled rows as independent would overstate
significance. The reported effective sample sizes are simple date/block
heuristics, not estimated independent sample counts or p-values; the
every-fifth variant still has cross-symbol and possible longer-range
dependence. Its sampling is every fifth **eligible** row per symbol, and
both variants are separately trained. The probability model is research
code; it is not exposed by `/signal` or used for position sizing.

Source: [`probability_holdout.json`](research/results/probability_holdout.json).

## Assumptions and limitations

- The API backtest applies a single configurable cost to each change in the
  strategy position, defaulting to 0.001 (0.1%) of the amount traded. It
  represents commission plus slippage as one flat rate, not separately
  modeled spread, commission, or volatility-sensitive slippage. Its
  buy-and-hold return is the unadjusted close-to-close price ratio and has
  no trading-cost deduction.
- The ablation study used a fixed 0.001 cost on position changes, including
  its buy-and-hold benchmark's initial entry; it used next-open fills and
  did not charge a forced closing liquidation. Its cost-inclusive benchmark
  is therefore not identical to the API's cost-free benchmark return. The
  probability evaluation uses Brier score, not a trading-cost model.
- Sharpe assumes a zero risk-free rate, and the simulated cash balance earns
  nothing. The API backtest annualizes using 365 daily periods when at least
  20% of bars fall on weekends (the everyday-market/crypto heuristic), and
  252 otherwise. The US-equity research study uses 252.
- Positions are long-only and sized from 0% to 10%; the buy-and-hold
  benchmark is 100% invested. The selected universe contains survivors and
  correlated symbols. One split, one study cost level, and one sizing rule
  cannot establish generality. The ablation holdout was not used in that
  study's selection, but overlaps data previously used in project design.
