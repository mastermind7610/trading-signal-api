"""Fit and freeze the probability models on the training window only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research.config import RESULTS_DIR  # noqa: E402
from research.probability import (  # noqa: E402
    cached_prices,
    fit_training_variants,
    write_training_artifact,
)

ARTIFACT_PATH = RESULTS_DIR / "probability_models.json"


def main() -> int:
    if ARTIFACT_PATH.exists():
        print(f"Refusing to overwrite {ARTIFACT_PATH.name}: artifact already exists.")
        return 1
    models = fit_training_variants(cached_prices())
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    write_training_artifact(models, ARTIFACT_PATH)
    print(f"Wrote {ARTIFACT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
