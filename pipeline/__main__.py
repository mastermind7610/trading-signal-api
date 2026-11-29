"""Lets the daily run be started with `python -m pipeline`. See pipeline/cli.py."""

import sys

from pipeline.cli import main
from services.logging_config import configure_logging

if __name__ == "__main__":
    # Here rather than in main(), which the tests call and whose stderr they
    # compare line by line. The report the run prints stays on stdout; log
    # lines go to stderr.
    configure_logging()
    sys.exit(main())
