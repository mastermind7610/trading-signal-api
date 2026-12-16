# Forward-test readiness and analytics audit

This is an operational and engineering audit, not a change to the
[pre-registration](../research/FORWARD_TEST.md). The strategy is frozen at
`5299752e3f6bf9d989d2b12a239a95697b1a2a5f`; this work does not activate the
paper-trading test or modify the frozen research results.

The [engineering audit and research priorities](QUANTITATIVE_AUDIT.md)
cover the December cutover, July evaluation and separate research work.

## Operational observations (2026-12-12)

- **Verified:** the latest GitHub Actions deployment
  [run](https://github.com/mastermind7610/trading-signal-api/actions/runs/48063467965)
  completed successfully on 2026-12-08 at 12:50:59 UTC for commit
  `6b0d85891a441ee2032dd7296a0a33892ef8fe12`. Its test and deploy jobs
  succeeded.
- **Verified by read-only Azure inspection:** the `trading-simms` Container
  App was running and provisioned successfully on the image tagged with that
  commit. The `trading-simms-daily-run` job was provisioned with the same
  image, the `0 6 * * 2-6` schedule, one retry, and the command for SPY, AAPL,
  MSFT and NVDA.
- **Verified by read-only Azure inspection:** the job's environment included
  `MONGODB_URI` but not `PAPER_LEDGER_COST_CONFIG`, so the job is configured
  for the legacy flat-cost default. No secret values were recorded here.
- **Verified by read-only Azure inspection:** the five executions dated
  December 8–12 reported success. The latest ran on December 12 from
  06:00:00 to 06:00:30 UTC. A successful execution does not establish that
  each symbol acquired a new ledger record.
- **Verified by read-only MongoDB inspection:** SPY, AAPL, MSFT and NVDA
  each had 15 ledger documents dated from 2026-11-20 through 2026-12-11.
  All were legacy entries; none had a component-mode start marker. A unique
  compound index on `(symbol, trade_date)` exists. This establishes the
  presence of persisted records and the index, not complete historical
  coverage, correct values, or prospective execution of the future test.
- **Unverified:** actual broker fee assumptions, proof that the planned
  component-mode switch occurs prospectively, and the complete session and
  price evidence needed for a forward evaluation. The cost config is still
  to be supplied before activation; do not infer rates from examples.

These observations are a dated snapshot, not a guarantee of current or
future service health. Inspect the run, job executions, deployment image and
ledger again before making a readiness decision.

## Offline validator

Run the validator from a checkout containing Git and the frozen commit:

```powershell
.\.venv\Scripts\python.exe -m scripts.forward_test_readiness <local-evidence.json> --as-of YYYY-MM-DD
```

Supply a local JSON object assembled from independently obtained evidence;
the tool does not download data, read a database, modify the ledger, change
configuration, or place orders. `--as-of` is the last completed session or
an earlier cutoff, not a still-trading day. If omitted, the cutoff defaults
to the previous calendar day. The CLI blocks today and future dates unless
`--rehearsal` explicitly labels a synthetic exercise. Use the exchange date
when choosing a completed cutoff. Do not place credentials in the evidence file.

The input has five top-level keys:

- `cost_config` carries the full broker-derived `CostConfig` object. Explicitly
  include every field, including nullable optional fields as `null` where
  appropriate. Supply numbers as JSON numbers. The validator rejects strings
  and booleans as rates and suppresses invalid input values in cost errors.
  See [`CostConfig`](../services/costs.py).
- `expected_sessions`: a nonempty, sorted, unique list of ISO trading dates
  in the registered window, from an independent calendar or other documented
  source. A weekday rule is not an exchange calendar.
- `sessions_through`: an ISO date declaring the last date through which the
  supplied session list is complete; it must cover the requested cutoff (or
  the registered end date if earlier).
- `previous_session`: the ISO date of the final completed session before the
  registered window.
- `symbols`: an object with exactly `SPY`, `AAPL`, `MSFT`, and `NVDA`. Each
  value supplies `instrument_currency`, `opening_state`, `bars`, and
  `ledger`. The opening state has `equity`, `cash`, `position_value`, and
  `shares`; these should reflect the previous close. The shares are the
  position value divided by the first component entry's previous close,
  which is how the frozen start infers them. Each bar is an object with
  `date`, `open`, and `close`, split- and dividend-adjusted like the
  pipeline's own downloads, from one download made after the last session
  checked. Include the previous-session bar and all expected completed
  sessions through the cutoff. Ledger entries may use the
  MongoDB document shape with a nested `day`, or the flattened API
  response-entry shape. Include the required component accounting, fill,
  signal, and price fields and the per-entry cost-config snapshot; provide
  the previous legacy entry for existing accounts, including its
  `position_after`. Omit `new_account` for an existing ledger. A genuinely
  new account requires `"new_account": true`, cash equal to configured
  starting equity, zero shares and no prior ledger history. Matching balances
  alone cannot distinguish it from an omitted legacy row. The December
  snapshot above indicates existing accounts for all four symbols.
  Never mix nested and flat accounting fields in one entry.
  For the [analytics report](FORWARD_TEST_ANALYTICS.md), also retain the
  prior-close `benchmark_input` when there was no first-day fill.

### What a PASS establishes

The validator checks the supplied calendar against the scheduled US equity
sessions in the [NYSE](https://www.nyse.com/trade/hours-calendars) and
[Nasdaq](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule)
calendars. Both schedule December 31 as the previous close and January 4 as
the first 2027 session. The offline cross-check covers the six scheduled
closures through June 30, leaving 123 scheduled sessions. A weekend or
scheduled holiday in the session list fails validation. The in-window bars
must match the supplied sessions through the cutoff in both directions.
An extra observation can shift a moving average even when every expected
date is present. Earlier warm-up bars may be included.
An omitted scheduled day within claimed coverage blocks
readiness pending independent review for an unexpected closure. Never use
this check to manufacture a missing session or to move the start.

For complete exports the validator replays the supplied signals and prices
in trade-date order with the frozen [sizing](../services/decisions.py) and
[accounting](../pipeline/ledger.py) functions. It verifies targets, fills,
costs, cash, shares, marked equity and daily returns. For example, a cash-only
account with no fills and no interest must have a zero daily return. An
unchanged target can still have a changing market value. A legacy account
starts the replay at the exact target in the last legacy row. Missing that
target blocks the check. An invalid target or a disagreement with
`opening equity × target = opening position value` fails it. The legacy
identity stops applying after activation. The replay carries the shares
and the last target separately. It stops at the first mismatch
per account to avoid a cascade of errors caused by one bad row. Dated bars
and ledger rows after the requested test cutoff or June 30 are excluded.

The report prints individual checks and an overall `PASS`, `FAIL`, or
`BLOCKED`; the command exits 0, 1, or 2 respectively. A pre-activation test,
missing broker assumptions or missing evidence cannot be declared ready. An
independent completeness and provenance review remains necessary: supplied
calendar dates may omit sessions, a saved bar does not prove its source,
and a ledger trade date does not prove when the entry was written. The
validator compares HEAD, the Git index and working-tree content of the registered
files with the local frozen Git commit. It checks the actual source bytes
against Git blob IDs after normalizing CRLF, so index flags cannot conceal
an edit. Missing Git history blocks the check
without fetching it. The comparison cannot establish what was deployed or
whether a historical change was later reverted. It cannot establish a
baseline's authenticity. It rejects confidence scores with more than two
decimal places and requires 0.50 on HOLD. The legacy target must be reachable
by the frozen sizing function at one of the 46 possible confidence levels.

Include 55 consecutive warm-up sessions ending December 31 for a complete
signal cross-check. With at least 21 preceding closes, the validator checks
fill volatility against the sample deviation of 20 returns. With 55 it also
checks the signal, confidence and supplied reason using the frozen functions.
Only the preceding feature row is passed to the decision logic. An earlier
gap shortens the usable history. The report counts how many decisions could
be checked. A partial history can still pass accounting while leaving early
signals unverified. A difference from a later download needs investigation
against the archived input for the run. Never replace the ledger to make
the comparison agree. Broker provenance and live cloud state remain unverified.
Retain the opening legacy account state, dated inputs and job-execution
records, and verify them separately.

### Evidence to retain at the switch

1. Select and record the broker and real cost assumptions before January 1.
   Keep the scheduled job in legacy mode through the December 31 close.
   Verify all four legacy rows after the job records them. A missing row
   must be resolved before the switch. Keep the timestamped execution logs.
2. Save the December 31 signal inputs for each symbol, especially the
   rolling volatility. The benchmark buys even if the strategy stays in
   cash. On a no-fill day the ledger stores `fill_volatility = null`.
   Preserve the job's dated signal log and the contemporaneous price history.
   The sample standard deviation of 20 close-to-close returns requires
   21 completed closes ending December 31. Never include January 4 in it.
3. Only after verifying the previous close, enable the same recorded
   `components_v1` assumptions for all four accounts before processing
   January 4. Verify all four start markers and snapshots against the
   dated job records. The offline check cannot certify that a row was
   written prospectively or that the benchmark inputs were archived.
4. Keep the original exports, run IDs, image identifiers and hashes outside
   the repository. On July 1 use `--as-of 2027-06-30`. If required evidence
   is missing, report the gap and follow the registered incomplete-test
   rule. Never shift the start or manufacture a prospective entry.

An offline run on 2026-12-12 with an empty evidence object returned
**BLOCKED**: the local frozen files matched the registered commit, but no
broker config, calendar, previous session, or per-symbol evidence was supplied
to that run. The separate live observations above do not make an empty
evidence export complete. No activation was attempted.

### Prices from different downloads

Yahoo Finance rescales earlier adjusted prices after every dividend and
split, and each scheduled run records prices from that morning's download.
After an ex-dividend date, a run's previous close therefore differs from the
close the prior run recorded, and no single later download matches every
recorded price. The validator compares each entry's open-to-close and
overnight price ratios with the supplied bars instead of price levels,
because a common rescaling cancels out of a ratio. The tolerance is 0.1
basis point: wide enough for rounding in downloaded prices, narrow enough to
detect a one-cent error on a $600 share. Price levels are not independently
verified; the replay uses the prices each entry recorded.

The validator also compares each component entry's previous close with the
close recorded one session earlier. A difference means earlier prices were
rescaled between the two runs; the report names the date and the factor.
The frozen ledger carries shares from one run to the next unchanged, so:

- With no shares held, the account is unaffected and the check passes.
- With shares held and a factor strictly between 0.8 and 1.25, the heuristic
  passes the row and flags a possible dividend or revision. The factor alone
  cannot identify the event.
  Verify all flagged dates independently for both accounts, even on days
  when only the benchmark holds shares. Disclose any uncredited dividends.
- With shares held and a factor at or outside those bounds, the rescaling is the
  size of a split. The ledger does not rescale its shares, so its marked
  equity is suspect from that date and the check fails. A 5-for-4 split
  produces a factor of 0.8. The separate paired report withholds its rule
  decision on any flagged rescaling because the benchmark also holds shares.

These checks were added on 2026-12-14, after an end-to-end test showed that
an honestly written ledger failed on every symbol after one ex-dividend
date. The [audit](QUANTITATIVE_AUDIT.md#corporate-actions-and-the-component-ledger)
explains the cause and its effect on the benchmark comparison.

## Performance capabilities before the offline report

| Measure | Existing behavior | Gap for forward evaluation |
| --- | --- | --- |
| Sharpe | Backtest computes annualized zero-risk-free strategy Sharpe from daily returns using sample standard deviation; it rounds to four decimals and reports zero when undefined. | No benchmark daily Sharpe or four-symbol paired evaluator. The pre-registration requires undefined ratios to make the outcome inconclusive and comparisons at sufficient precision. |
| Maximum drawdown | Backtest computes peak-to-trough strategy drawdown, including initial equity as a possible peak. | No independent forward-ledger report or paired benchmark drawdown. |
| Sortino | No existing implementation identified. | Requires an explicit target return, downside-deviation convention, annualization, and treatment of no downside observations. |
| Annualized volatility | No explicit reported metric identified. | Requires a documented returns series, sample convention, annualization, and missing-data behavior. |
| Turnover | Backtest reports a trade count; the component ledger records fill notional and traded fraction. | Trade count is not turnover; no accumulated forward turnover metric is reported. |
| Transaction costs | Component backtest and ledger record costs by component. The component backtest's reported cost totals include a hypothetical final exit. | Forward evaluation needs actual entry/fill costs separately from any hypothetical liquidation, with legacy costs kept distinct. |
| Benchmark-relative performance | Component backtest provides separate strategy and buy-and-hold mark-to-market and liquidated returns. Legacy buy-and-hold is cost-free. | No aligned benchmark daily series, paired Sharpe differences, or registered four-symbol success evaluation. |

The existing component backtest's top-level cumulative returns represent
hypothetical liquidation, whereas the pre-registration calls for
mark-to-market comparison without a hypothetical exit. Its undefined-Sharpe
fallback is also different. Do not substitute those top-level outputs for
the registered outcome.

## Phase 3 implementation

The following original design is now implemented in the
[offline analytics report](FORWARD_TEST_ANALYTICS.md). A rehearsal uses
the dated ledger marks for both sides. Confirmation of price-vintage
comparability, operational evidence and broker assumptions remains open.

### Original design

Build a separate offline evaluator that consumes validated exported component
ledger records, opening account state, independently sourced completed bars
and sessions, and the recorded config. Reconstruct the registered
cost-inclusive buy-and-hold account at the first open with the shared frozen
`fill_costs`, its affordability rule, and signal-day volatility; use aligned
dates and no hypothetical final exit. Decide before activation which prices
mark it: a fresh adjusted download credits the benchmark's dividends, while
the strategy ledger credits none (see the audit).
Calculate daily net equity returns and full-precision per-symbol Sharpe
values with zero risk-free rate, sample standard deviation and `sqrt(252)`,
leaving undefined values undefined.
Evaluate success only when all four symbols have complete, valid evidence:
median paired Sharpe difference strictly positive and at least three strict
wins. Report net returns and paired differences as descriptive metrics.

Keep additional research metrics in a separate exploratory section: Sortino
with a pre-specified downside convention and undefined cases, annualized
sample volatility, drawdown from opening equity, turnover as summed absolute
fill notional divided by previous-close equity, actual USD cost components,
and benchmark-relative return. None changes the registered success rule.

Use hand-computable synthetic paths to test first-day loss, zero variance,
missing and misaligned sessions, carry-in positions, entry fees, no synthetic
exit, ties, the three-of-four boundary, and the median of paired differences
versus the difference of medians. Do not rerun the historical holdout or
change production trading logic to implement the proposal.
