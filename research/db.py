"""SQLite storage for instruments, dated snapshots, run history and the RAG corpus."""
import sqlite3

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS instruments (
    isin TEXT PRIMARY KEY, name TEXT, nse_symbol TEXT, nse_series TEXT, bse_code TEXT,
    bse_symbol TEXT, bse_group TEXT, close REAL, price_date TEXT, sector TEXT, industry TEXT,
    market_cap REAL, meta_updated TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_date TEXT, as_of_ist TEXT, price_date TEXT, isin TEXT, name TEXT, symbol TEXT,
    exchange TEXT, series TEXT, yahoo TEXT, sector TEXT, industry TEXT, close REAL,
    ret_1y REAL, nifty500_1y REAL, excess_1y REAL, sector_benchmark TEXT, sector_bench_1y REAL,
    turnover_20d_cr REAL, vol_1y REAL, mcap_cr REAL, flags TEXT, overall_rank INTEGER,
    bullish INTEGER, bullish_score INTEGER, bullish_detail TEXT, under_cap INTEGER,
    PRIMARY KEY (snapshot_date, isin)
);
CREATE TABLE IF NOT EXISTS list_members (isin TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS runs (
    snapshot_date TEXT PRIMARY KEY, started_ist TEXT, finished_ist TEXT, price_date TEXT,
    status TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, isin TEXT, source_type TEXT, title TEXT, url TEXT, publisher TEXT,
    published_at TEXT, retrieved_at TEXT, content_note TEXT, dedupe_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, doc_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    isin TEXT, idx INTEGER, text TEXT, embedding BLOB
);
CREATE INDEX IF NOT EXISTS chunks_isin ON chunks(isin);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text);
CREATE TABLE IF NOT EXISTS ingest_log (isin TEXT, source_type TEXT, fetched_at TEXT, gap TEXT,
    PRIMARY KEY (isin, source_type));
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn
