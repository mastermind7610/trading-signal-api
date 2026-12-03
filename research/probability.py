"""Research orchestration for the directional probability model."""

from __future__ import annotations

from datetime import date

from research.config import LAST_DAY, SYMBOLS, TUNING_LAST_DAY
from research.engine import load_prices
from services.probability import ProbabilityModel, build_observations, fit_probability_model

HOLDOUT_START = date.fromordinal(TUNING_LAST_DAY.toordinal() + 1)


def cached_prices() -> dict[str, object]:
    """Load the manifest-verified research bars; no network access."""
    return {symbol: load_prices(symbol) for symbol in SYMBOLS}


def fit_training_variants(prices: dict[str, object]) -> dict[str, ProbabilityModel]:
    """Fit both variants using training rows only."""
    models = {}
    for name, sample_every in (("pooled", 1), ("non_overlapping", 5)):
        observations = build_observations(
            prices,
            start=date(2012, 1, 1),
            end=TUNING_LAST_DAY,
            sample_every=sample_every,
        )
        models[name] = fit_probability_model(
            observations,
            train_start=date(2012, 1, 1),
            train_end=TUNING_LAST_DAY,
            sampling=name,
        )
    return models


def holdout_observations(prices: dict[str, object], *, sample_every: int):
    """Build holdout labels with training history available for warm-up."""
    return build_observations(
        prices,
        start=HOLDOUT_START,
        end=LAST_DAY,
        sample_every=sample_every,
        feature_history_start=date(2012, 1, 1),
    )
