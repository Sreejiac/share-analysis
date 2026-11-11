"""One-time download of about 14 months of official NSE and BSE daily files. Safe to rerun."""
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research.bars import backfill  # noqa: E402
from research.config import IST  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
print(backfill(datetime.now(IST).date()))
