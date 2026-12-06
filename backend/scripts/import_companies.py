"""
Import (or refresh) the company ESG ratings dataset by hand.

    python -m scripts.import_companies [path/to/data.csv]

Not needed for a first run: the API imports the bundled file itself
when its companies table is empty. Re-running is safe — existing rows
are updated, not duplicated.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.company_import import DEFAULT_PATH, run  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH)
