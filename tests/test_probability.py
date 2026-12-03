from datetime import date

import numpy as np
import pandas as pd
import pytest

from services.probability import (
    ProbabilityObservation,
    brier_score,
    build_observations,
    effective_sample_size,
    evaluate_model,
    fit_probability_model,
    predict_probability,
    signed_crossover_strength,
)


def _prices(length=140):
    index = pd.date_range("2012-01-01", periods=length, freq="B")
    close = pd.Series(np.linspace(100, 180, length), index=index)
    return pd.DataFrame({"Close": close, "Open": close}, index=index)


def test_signed_strength_preserves_direction():
    assert signed_crossover_strength(
        {"ma_20": 102.0, "ma_50": 100.0, "rolling_volatility": 0.01}
    ) == pytest.approx(2.0)
    assert signed_crossover_strength(
        {"ma_20": 98.0, "ma_50": 100.0, "rolling_volatility": 0.01}
    ) == pytest.approx(-2.0)


def test_training_observations_do_not_cross_end_boundary():
    observations = build_observations(
        {"TEST": _prices()}, start=date(2012, 1, 1), end=date(2012, 6, 30)
    )
    assert observations
    assert max(row.as_of for row in observations) <= date(2012, 6, 25)


def test_every_fifth_sample_is_smaller_and_non_overlapping():
    prices = {"TEST": _prices()}
    pooled = build_observations(prices, start=date(2012, 1, 1), end=date(2012, 6, 30))
    sampled = build_observations(
        prices, start=date(2012, 1, 1), end=date(2012, 6, 30), sample_every=5
    )
    assert len(sampled) < len(pooled)
    assert len(sampled) == pytest.approx(len(pooled) / 5, abs=1)


def test_model_scores_deciles_and_records_counts():
    observations = [
        ProbabilityObservation("T", date(2012, 1, day), float(day), day % 2)
        for day in range(1, 21)
    ]
    model = fit_probability_model(
        observations, train_start=date(2012, 1, 1), train_end=date(2012, 1, 31)
    )
    probability, decile = predict_probability(model, 10.5)
    assert 0 <= probability <= 1
    assert 1 <= decile <= 10
    assert sum(model.observations) == 20


def test_boundary_rejects_post_cutoff_observation():
    observations = [ProbabilityObservation("T", date(2022, 1, 1), 1.0, 1)]
    with pytest.raises(ValueError, match="training boundary"):
        fit_probability_model(
            observations, train_start=date(2012, 1, 1), train_end=date(2021, 11, 16)
        )


def test_effective_sample_size_and_overlap_warning_are_reported():
    observations = [
        ProbabilityObservation("T", date(2012, 1, day), float(day), day % 2)
        for day in range(1, 21)
    ]
    model = fit_probability_model(
        observations, train_start=date(2012, 1, 1), train_end=date(2012, 1, 31)
    )
    result = evaluate_model(model, observations, overlapping=True)
    assert result["raw_observations"] == 20
    assert result["effective_sample_size"] == 4
    assert "overstated" in result["pooled_significance_warning"]
    assert result["reliability_curve"]
    assert {"raw_observations", "effective_sample_size"}.issubset(
        result["reliability_curve"][0]
    )
    assert brier_score([0.5, 0.5], [0, 1]) == pytest.approx(0.25)


def test_non_overlapping_ess_uses_sampled_dates():
    observations = [
        ProbabilityObservation("T", date(2012, 1, day), float(day), day % 2)
        for day in range(1, 21, 5)
    ]
    assert effective_sample_size(observations, horizon=5, overlapping=False) == 4
