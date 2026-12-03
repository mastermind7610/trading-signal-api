# Directional probability signal

## Contract

The signal estimates `P(Close[t+5] > Close[t])` from signed crossover strength.
The training window ends on 2021-11-16, matching the existing research split;
the holdout begins on 2021-11-17. Training never reads a row or label after its
inclusive cutoff.

## Dependence and robustness

Five-day labels overlap: consecutive rows share four of their five forward
closes. The ten symbols also move together. Therefore raw pooled row counts are
not independent observations and pooled significance is overstated under
overlap. Every report includes raw observations, distinct dates, and a
conservative time-block effective sample size (ESS). ESS is descriptive, not a
p-value, and does not fully remove cross-sectional correlation.

The primary result uses every eligible row. A robustness result is trained and
scored after sampling every fifth eligible trading day per symbol. It is
reported next to the pooled result, with the same Brier-score comparison to the
unconditional training base rate.

## Model and output

Signed strength is `((MA20 - MA50) / abs(MA50)) / rolling_volatility`. Training
strengths are divided into ten empirical deciles, and each decile maps to its
observed upward frequency. The artifact records cut points, counts, successes,
base rate, data hashes, cutoff, and sampling variant.

Evaluation reports model Brier score, unconditional-base-rate Brier score,
improvement, raw counts, distinct dates, ESS, and the overlap warning above.
The reliability table reports predicted probability versus observed upward rate
for each predicted bucket.

## Integration

`services/probability.py` provides shared fitting/scoring primitives. The
existing `/signal` decision and `confidence` remain unchanged. Once a frozen
model artifact is approved, the probability can be added as observational
metadata using the same feature row already consumed by the signal. It does
not change daily position sizing in this phase.
