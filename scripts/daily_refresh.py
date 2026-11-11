"""Run the daily snapshot. Scheduled by scripts/register_task.ps1.

Usage: python scripts/daily_refresh.py [--meta-budget SECONDS]
A larger budget (e.g. 7200) on first run backfills sector data for more shares.
"""
import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research.config import DATA_DIR  # noqa: E402
from research.refresh import run_refresh  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--meta-budget", type=float, default=900)
args = parser.parse_args()

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(DATA_DIR / "refresh.log", encoding="utf-8"), logging.StreamHandler()],
)
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

result = run_refresh(args.meta_budget)
logging.info("%s", result)
sys.exit(0 if result["status"] != "failed" else 1)
