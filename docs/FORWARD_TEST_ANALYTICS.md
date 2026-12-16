# Offline performance report

The [registration](../research/FORWARD_TEST.md) remains a draft. This
report reads local exports and performs arithmetic only. It cannot enable
costs, start a job, place an order, certify an execution timestamp or
establish a trading edge.

## Run a rehearsal

Use the [readiness evidence format](FORWARD_TEST_READINESS.md#offline-validator).
Keep exports outside Git. The second command emits one JSON object.

```powershell
$evidence = "C:\path\to\synthetic-evidence.json"
.\.venv\Scripts\python.exe -m scripts.forward_test_readiness $evidence --as-of 2027-01-05 --rehearsal
.\.venv\Scripts\python.exe -m scripts.forward_test_analytics $evidence --as-of 2027-01-05 --rehearsal
```

Without `--rehearsal` both commands reject a cutoff of today or later.
The default cutoff is yesterday on the host. Always choose a date that
has ended in New York. A calendar supplied in the JSON must independently
cover the cutoff. The [NYSE](https://www.nyse.com/trade/hours-calendars)
and [Nasdaq](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule)
schedules imply 123 sessions from January 4 through June 30, 2027. A
surprise closure requires independent review. July 1 is the scheduled
evaluation date. No July return enters the calculation.

### Required opening evidence

For each symbol, supply the last legacy row and opening state. Only a
documented new account may use `new_account: true`. The strategy may
inherit a position without paying another entry fee. The benchmark starts
in cash with that same account's opening equity, so it always pays for
its first purchase. This asymmetry is part of the registration.

For each symbol archive the signal log's `rolling_volatility` at the
December 31 close. Under that symbol's object, `benchmark_input` contains
`signal_date` (the ISO date `2026-12-31`) and `rolling_volatility` (a
finite, nonnegative daily standard deviation expressed as a fraction).
If the strategy traded on January 4, the ledger's `fill_volatility`
also records that input. Either source suffices and both must agree
if supplied. A strategy in cash may have no fill and therefore no
recorded volatility. Missing both sources blocks the comparison even
if the cost multiplier happens to be zero.

The independent bars can corroborate this number when all 21 preceding
closes are available. A later download cannot replace the dated input.
Archive 55 consecutive completed closes through December 31 to also
cross-check the earliest 20/50 signals and the five-session MA50 slope.

## How to read the JSON

| Field | Interpretation |
| --- | --- |
| `status`, `checks` | PASS (exit 0) means the supplied evidence supports the requested calculation. FAIL (1) indicates a contradiction or calculation error. BLOCKED (2) means evidence or review is missing. |
| `rehearsal`, `through`, `sessions` | Identifies synthetic use, the capped cutoff and dates actually measured. |
| `inputs`, `cost_config` | Per-account opening state, first-fill benchmark volatility and explicit shared cost assumptions. |
| `paired_metrics`, `medians` | Net strategy and benchmark returns, Sharpes and their paired differences for all four symbols. No account is dropped. |
| `registered_rule` | PENDING for a valid prefix. INCONCLUSIVE for inadequate evidence, unresolved rescaling or an undefined required Sharpe. MET and NOT_MET describe the arithmetic on a full window. A rehearsal has no prospective standing. |
| `supplementary` | Separate risk, turnover and cost diagnostics for each strategy and benchmark. |

The CLI uses the [readiness validator](../scripts/forward_test_readiness.py)
before calculating any pair. It discards pre-window and post-cutoff
observations from returns and costs, orders entries by the validated
session list and never fills gaps with zero returns. The four accounts
have separate capital. A median describes their typical result. It
cannot measure the return or turnover of a pooled account.

The benchmark uses the ledger's dated open and close on every session.
The frozen [apply_day](../pipeline/ledger.py) receives a constant target
of 1. Its first buy solves for the largest affordable notional given
cash and the four fee components by bisection. The constant target then
carries shares and residual cash without rebalancing. Both sides finish
at the last marked close. The report charges no final sale.

Historical adjusted prices can change between downloads. The frozen
ledger carries the same share count across runs. A split or a dividend
can therefore distort the comparison. When readiness detects a material
rescaling even while the strategy holds cash, the benchmark may still
hold shares. The report marks those figures provisional and blocks the
decision. Investigate against archived prices and job records. There is
no automatic share repair, dividend credit or override. Any change to
the registered accounting or evaluation requires a new registration.

## Mathematics and implementation

The pure Python [summarizer](../services/performance.py) takes opening
equity and chronological component days. Its immutable result retains
the daily return sequence for independent checks. Let `E₀` be opening
equity and `Eₜ` a net closing mark. A ratio requires positive finite
equity. For `n` sessions use the following conventions.

| Quantity | Calculation and rationale |
| --- | --- |
| Daily and period returns | `rₜ = Eₜ / Eₜ₋₁ − 1` and `R = Eₙ / E₀ − 1`. The first day includes any entry cost. Net equity already includes costs. |
| Annualized volatility | `s × √252`, where `s² = Σ(rₜ − mean(r))² / (n − 1)`. Sample volatility is undefined with fewer than two returns. |
| Sharpe | `√252 × mean(r) / s` with zero risk-free return. Zero variance or too few observations produces JSON `null`. Never round before comparing. |
| Sortino | `√252 × mean(r) / √(Σ min(rₜ, 0)² / n)`. Gains contribute zero shortfall and count in the denominator. No downside gives `null`. |
| Maximum drawdown | `minₜ(Eₜ / max(E₀, …, Eₜ) − 1)`. The running peak includes opening equity. A first-day loss is visible even after full recovery. |
| Gross turnover | Sum absolute fill notional divided by prior equity, day by day. Both purchases and sales count. The period total can exceed 1. Drift without trading contributes zero. |
| Actual cost attribution | Sum the recorded USD commission, half-spread, slippage and FX conversion separately with `math.fsum`. Reconcile their total with recorded charges. These are paid amounts, not a counterfactual return without costs. |
| Relative performance | Subtract the matching benchmark's net return and Sharpe from the strategy's values separately, then take the median of each set of four differences. |

For example, equity of 100 → 80 → 100 gives returns of −20% and +25%,
a period return of zero and a drawdown of −20%. The arithmetic daily
mean is +2.5%. This is why the Sharpe numerator and compounded return
can tell different stories.

Only the four unrounded paired Sharpe differences enter the registered
rule. Sort the four differences and average the middle two. That median
must be strictly positive and at least three individual differences must
be strictly positive. Ties give no win. Net returns are descriptive.
Undefined supplementary ratios have no effect on the rule.

Before using any output, separately review the broker source, deployed
code and dependency versions, original inputs, clock and job history,
interruption log and whether records were produced prospectively. A
short window with four correlated symbols cannot establish an edge.
