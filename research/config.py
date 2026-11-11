"""Central settings. Databases live outside OneDrive because sync can lock live SQLite files."""
import os
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_DIR / ".env")

IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = Path(os.getenv("SHARE_RESEARCH_DATA", Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ShareResearch"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "research.db"
MODEL_CACHE = DATA_DIR / "models"
SNAPSHOT_DIR = PROJECT_DIR / "snapshots"
SNAPSHOT_DIR.mkdir(exist_ok=True)

GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")

PRICE_CAP = 300.0
REFRESH_DEADLINE = time(8, 30)
ROWS_PER_SECTOR = 10
ROWS_IT_SECTOR = 6  # "somewhat less emphasis on IT"
IT_SECTOR = "Technology"
UNCLASSIFIED = "Unclassified"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)

MARKET_BENCHMARK = ("^CRSLDX", "Nifty 500")
SECTOR_BENCHMARKS = {
    "Technology": ("^CNXIT", "Nifty IT"),
    "Financial Services": ("NIFTY_FIN_SERVICE.NS", "Nifty Financial Services"),
    "Healthcare": ("^CNXPHARMA", "Nifty Pharma"),
    "Consumer Cyclical": ("^CNXCONSUM", "Nifty India Consumption"),
    "Consumer Defensive": ("^CNXFMCG", "Nifty FMCG"),
    "Industrials": ("^CNXINFRA", "Nifty Infrastructure"),
    "Basic Materials": ("^CNXMETAL", "Nifty Metal"),
    "Energy": ("^CNXENERGY", "Nifty Energy"),
    "Utilities": ("^CNXENERGY", "Nifty Energy"),
    "Real Estate": ("^CNXREALTY", "Nifty Realty"),
}
