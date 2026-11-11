"""Central settings. Data lives in Supabase; only the embedding model and logs are kept on disk."""
import os
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_DIR / ".env")


def _load_hosted_secrets(names: tuple[str, ...]) -> None:
    """On Streamlit Community Cloud, settings come from the app's secrets instead of a .env file."""
    missing = [n for n in names if not os.getenv(n)]
    if not missing:
        return
    try:
        import streamlit as st
        for name in missing:
            if name in st.secrets:
                os.environ[name] = str(st.secrets[name])
    except Exception:  # no secrets file: running locally or in a scheduled job, where .env or env vars apply
        pass


_load_hosted_secrets(("SUPABASE_DB_URL", "GROQ_API_KEY", "YOUTUBE_API_KEY", "GROQ_MODEL"))

IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = Path(os.getenv("SHARE_RESEARCH_DATA", Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ShareResearch"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
LEGACY_SQLITE_PATH = DATA_DIR / "research.db"  # read only by scripts/migrate_to_supabase.py
MODEL_CACHE = DATA_DIR / "models"
SNAPSHOT_DIR = PROJECT_DIR / "snapshots"
SNAPSHOT_DIR.mkdir(exist_ok=True)

SUPABASE_DB_URL = os.getenv("SUPABASE_DB_URL", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")
SNAPSHOT_KEEP_DAYS = 45  # Supabase's free tier holds 500 MB, so old rows are pruned
BAR_KEEP_DAYS = 430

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
