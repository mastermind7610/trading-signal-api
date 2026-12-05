"""Historical base-rate probability model for five-day directional moves.

The model is intentionally small and transparent: a signed crossover-strength
decile maps to the observed share of five-trading-day upward moves. Training
and holdout orchestration lives under ``research/``; this module contains the
shared feature, fitting, scoring, and evaluation primitives.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from services.features import build_features

DEFAULT_HORIZON = 5
DEFAULT_DECILES = 10


@dataclass(frozen=True)
class ProbabilityObservation:
    symbol: str
    as_of: date
    strength: float
    outcome: int


@dataclass(frozen=True)
class ProbabilityModel:
    model_version: str
    horizon_trading_days: int
    train_start: date
    train_end: date
    decile_edges: tuple[float, ...]
    probabilities: tuple[float, ...]
    observations: tuple[int, ...]
    rises: tuple[int, ...]
    base_rate: float
    sampling: str = "pooled"

    @property
    def deciles(self) -> int:
        return len(self.probabilities)


def signed_crossover_strength(row: Mapping[str, object]) -> float | None:
    """Return directional crossover strength from one feature row."""
    values = [row.get("ma_20"), row.get("ma_50"), row.get("rolling_volatility")]
    if any(value is None or pd.isna(value) for value in values):
        return None

    ma_20, ma_50, volatility = (float(value) for value in values)
    if ma_50 == 0 or not np.isfinite([ma_20, ma_50, volatility]).all():
        return None
    if volatility == 0:
        if ma_20 == ma_50:
            return 0.0
        return float(np.sign(ma_20 - ma_50) * np.inf)
    return float(((ma_20 - ma_50) / abs(ma_50)) / volatility)


def build_observations(
    prices_by_symbol: Mapping[str, pd.DataFrame],
    *,
    start: date,
    end: date,
    horizon: int = DEFAULT_HORIZON,
    sample_every: int = 1,
    feature_history_start: date | None = None,
) -> list[ProbabilityObservation]:
    """Build labeled observations without reading prices beyond ``end``.

    ``sample_every=5`` creates the non-overlapping robustness sample: each
    symbol contributes every fifth eligible trading date.
    """
    if horizon <= 0 or sample_every <= 0:
        raise ValueError("horizon and sample_every must be positive")

    observations: list[ProbabilityObservation] = []
    for raw_symbol, raw_prices in prices_by_symbol.items():
        symbol = raw_symbol.strip().upper()
        feature_prices = raw_prices.loc[
            pd.Timestamp(feature_history_start or start) : pd.Timestamp(end)
        ].copy()
        prices = feature_prices.loc[pd.Timestamp(start) : pd.Timestamp(end)]
        if prices.empty or "Close" not in prices.columns:
            continue
        if feature_prices.index[-1].date() > end:
            raise ValueError("prices beyond the requested end date were supplied")

        features = build_features(feature_prices)
        closes = feature_prices["Close"].to_numpy(dtype=float)
        eligible = 0
        for index in range(len(feature_prices) - horizon):
            as_of = feature_prices.index[index].date()
            if as_of < start or as_of > end:
                continue
            strength = signed_crossover_strength(features.iloc[index])
            if strength is None or not np.isfinite(strength):
                continue
            if eligible % sample_every:
                eligible += 1
                continue
            observations.append(
                ProbabilityObservation(
                    symbol=symbol,
                    as_of=feature_prices.index[index].date(),
                    strength=strength,
                    outcome=int(closes[index + horizon] > closes[index]),
                )
            )
            eligible += 1
    return observations


def _decile_edges(strengths: Sequence[float], deciles: int) -> tuple[float, ...]:
    if len(strengths) < deciles:
        raise ValueError("not enough observations to form deciles")
    edges = np.quantile(np.asarray(strengths), np.linspace(0, 1, deciles + 1))
    if len(np.unique(edges)) != len(edges):
        raise ValueError("crossover strength has tied quantiles; cannot form deciles")
    return tuple([-np.inf, *edges[1:-1], np.inf])


def _bucket(strength: float, edges: Sequence[float]) -> int:
    return int(np.searchsorted(np.asarray(edges[1:-1]), strength, side="right"))


def fit_probability_model(
    observations: Iterable[ProbabilityObservation],
    *,
    train_start: date,
    train_end: date,
    horizon: int = DEFAULT_HORIZON,
    deciles: int = DEFAULT_DECILES,
    sampling: str = "pooled",
) -> ProbabilityModel:
    rows = list(observations)
    if not rows:
        raise ValueError("no training observations")
    if any(row.as_of < train_start or row.as_of > train_end for row in rows):
        raise ValueError("training observations cross the training boundary")

    edges = _decile_edges([row.strength for row in rows], deciles)
    counts = [0] * deciles
    rises = [0] * deciles
    for row in rows:
        bucket = _bucket(row.strength, edges)
        counts[bucket] += 1
        rises[bucket] += row.outcome

    base_rate = float(sum(rises) / sum(counts))
    probabilities = tuple(rise / count for rise, count in zip(rises, counts, strict=True))
    return ProbabilityModel(
        model_version="crossover_base_rate_v1",
        horizon_trading_days=horizon,
        train_start=train_start,
        train_end=train_end,
        decile_edges=edges,
        probabilities=probabilities,
        observations=tuple(counts),
        rises=tuple(rises),
        base_rate=base_rate,
        sampling=sampling,
    )


def predict_probability(model: ProbabilityModel, strength: float) -> tuple[float, int]:
    """Score one finite signed strength and return probability plus decile."""
    if not np.isfinite(strength):
        raise ValueError("strength must be finite")
    decile = _bucket(strength, model.decile_edges)
    return model.probabilities[decile], decile + 1


def effective_sample_size(
    observations: Sequence[ProbabilityObservation], *, horizon: int, overlapping: bool
) -> int:
    """Conservative time-block ESS; cross-sectional correlation remains."""
    dates = len({row.as_of for row in observations})
    if not overlapping:
        return dates
    return max(1, dates // horizon) if dates else 0


def brier_score(predictions: Sequence[float], outcomes: Sequence[int]) -> float:
    if len(predictions) != len(outcomes) or not predictions:
        raise ValueError("predictions and outcomes must be non-empty and equal length")
    return float(np.mean((np.asarray(predictions) - np.asarray(outcomes)) ** 2))


def evaluate_model(
    model: ProbabilityModel,
    observations: Sequence[ProbabilityObservation],
    *,
    overlapping: bool,
) -> dict:
    predictions = [predict_probability(model, row.strength)[0] for row in observations]
    outcomes = [row.outcome for row in observations]
    raw_count = len(observations)
    result = {
        "sampling": model.sampling,
        "raw_observations": raw_count,
        "distinct_dates": len({row.as_of for row in observations}),
        "effective_sample_size": effective_sample_size(
            observations, horizon=model.horizon_trading_days, overlapping=overlapping
        ),
        "model_brier": brier_score(predictions, outcomes),
        "base_rate": model.base_rate,
        "base_rate_brier": brier_score([model.base_rate] * raw_count, outcomes),
        "pooled_significance_warning": (
            "Pooled significance is overstated under overlapping five-day labels "
            "and correlated symbols; ESS is conservative and is not an inferential p-value."
        ),
    }
    reliability = []
    for decile in range(model.deciles):
        bucket_rows = [
            row for row in observations if _bucket(row.strength, model.decile_edges) == decile
        ]
        if not bucket_rows:
            continue
        observed_rate = sum(row.outcome for row in bucket_rows) / len(bucket_rows)
        predicted = model.probabilities[decile]
        reliability.append(
            {
                "decile": decile + 1,
                "raw_observations": len(bucket_rows),
                "distinct_dates": len({row.as_of for row in bucket_rows}),
                "effective_sample_size": effective_sample_size(
                    bucket_rows, horizon=model.horizon_trading_days, overlapping=overlapping
                ),
                "mean_predicted_probability": predicted,
                "observed_up_rate": observed_rate,
                "calibration_gap": observed_rate - predicted,
            }
        )
    result["reliability_curve"] = reliability
    result["brier_improvement"] = result["base_rate_brier"] - result["model_brier"]
    result["beats_base_rate"] = result["brier_improvement"] > 0
    return result
