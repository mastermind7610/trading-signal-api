"""Research orchestration for the directional probability model."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from research.config import LAST_DAY, SYMBOLS, TUNING_LAST_DAY
from research.engine import load_prices
from services.probability import ProbabilityModel, build_observations, fit_probability_model

HOLDOUT_START = date.fromordinal(TUNING_LAST_DAY.toordinal() + 1)


def model_to_dict(model: ProbabilityModel) -> dict:
    def encode_edge(value: float):
        if value == float("-inf"):
            return "-inf"
        if value == float("inf"):
            return "inf"
        return value

    return {
        "model_version": model.model_version,
        "horizon_trading_days": model.horizon_trading_days,
        "train_start": model.train_start.isoformat(),
        "train_end": model.train_end.isoformat(),
        "decile_edges": [encode_edge(value) for value in model.decile_edges],
        "probabilities": list(model.probabilities),
        "observations": list(model.observations),
        "rises": list(model.rises),
        "base_rate": model.base_rate,
        "sampling": model.sampling,
    }


def model_from_dict(payload: dict) -> ProbabilityModel:
    def decode_edge(value):
        if value == "-inf":
            return float("-inf")
        if value == "inf":
            return float("inf")
        return float(value)

    return ProbabilityModel(
        model_version=payload["model_version"],
        horizon_trading_days=int(payload["horizon_trading_days"]),
        train_start=date.fromisoformat(payload["train_start"]),
        train_end=date.fromisoformat(payload["train_end"]),
        decile_edges=tuple(decode_edge(value) for value in payload["decile_edges"]),
        probabilities=tuple(float(value) for value in payload["probabilities"]),
        observations=tuple(int(value) for value in payload["observations"]),
        rises=tuple(int(value) for value in payload["rises"]),
        base_rate=float(payload["base_rate"]),
        sampling=payload["sampling"],
    )


def write_training_artifact(models: dict[str, ProbabilityModel], path: Path) -> None:
    manifest = json.loads((Path(__file__).resolve().parent / "data" / "manifest.json").read_text())
    payload = {
        "artifact_version": "crossover_base_rate_training_v1",
        "train_start": date(2012, 1, 1).isoformat(),
        "train_end": TUNING_LAST_DAY.isoformat(),
        "data_sha256": {
            symbol: manifest["files"][symbol]["sha256"] for symbol in SYMBOLS
        },
        "models": {name: model_to_dict(model) for name, model in models.items()},
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def read_training_artifact(path: Path) -> dict[str, ProbabilityModel]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {name: model_from_dict(model) for name, model in payload["models"].items()}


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
