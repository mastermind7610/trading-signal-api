"""One-shot holdout evaluation for both probability sampling variants.

This script intentionally is not run during development. It must be run only
after the training artifacts and their code/data hashes are frozen.
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research.config import RESULTS_DIR  # noqa: E402
from research.probability import (  # noqa: E402
    cached_prices,
    holdout_observations,
    read_training_artifact,
)
from services.probability import evaluate_model  # noqa: E402

RESULT_PATH = RESULTS_DIR / "probability_holdout.json"
ARTIFACT_PATH = RESULTS_DIR / "probability_models.json"


def main() -> int:
    if RESULT_PATH.exists():
        print(f"Refusing to overwrite {RESULT_PATH.name}: holdout already exists.")
        return 1
    if not ARTIFACT_PATH.exists():
        print(f"Refusing to run: {ARTIFACT_PATH.name} is missing.")
        return 1

    prices = cached_prices()
    models = read_training_artifact(ARTIFACT_PATH)
    results = {}
    for name, model in models.items():
        sample_every = 1 if name == "pooled" else 5
        observations = holdout_observations(prices, sample_every=sample_every)
        results[name] = evaluate_model(model, observations, overlapping=sample_every == 1)

    payload = {
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "results": results,
        "pooled_significance_warning": (
            "Pooled significance is overstated under overlapping five-day labels "
            "and correlated symbols. Compare the pooled result with the "
            "non-overlapping robustness result."
        ),
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
