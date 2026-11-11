"""One-time copy of the old local SQLite database into Supabase. Safe to rerun: each table is replaced."""
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research.config import LEGACY_SQLITE_PATH  # noqa: E402
from research.db import connect, copy_rows  # noqa: E402
from research.rag import vector_literal  # noqa: E402

PLAIN = {
    "instruments": "isin,name,nse_symbol,nse_series,bse_code,bse_symbol,bse_group,close,price_date,sector,industry,market_cap,meta_updated",
    "snapshots": "snapshot_date,as_of_ist,price_date,isin,name,symbol,exchange,series,yahoo,sector,industry,close,ret_1y,nifty500_1y,"
                 "excess_1y,sector_benchmark,sector_bench_1y,turnover_20d_cr,vol_1y,mcap_cr,flags,overall_rank,bullish,bullish_score,bullish_detail,under_cap",
    "list_members": "isin,first_seen,last_seen",
    "runs": "snapshot_date,started_ist,finished_ist,price_date,status,notes",
    "ingest_log": "isin,source_type,fetched_at,gap",
    "bar_files": "exchange,date,status",
    "corp_actions": "symbol,isin,ex_date,subject,factor",
    "daily_bars": "exchange,code,date,isin,open,high,low,close,volume",
}


def clean(row: tuple) -> tuple:
    return tuple(v.replace("\x00", "") if isinstance(v, str) else v for v in row)


if not LEGACY_SQLITE_PATH.exists():
    sys.exit(f"No local database at {LEGACY_SQLITE_PATH}")
src = sqlite3.connect(LEGACY_SQLITE_PATH)

only_documents = "--only-documents" in sys.argv  # rerun just the search index after a failure there
for table, columns in ({} if only_documents else PLAIN).items():
    started = time.time()
    with connect() as c, c.transaction():
        c.execute(f"TRUNCATE {table}")
        copy_rows(c, table, columns.split(","), (clean(r) for r in src.execute(f"SELECT {columns} FROM {table}")))
        count = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    print(f"{table}: {count:,} rows in {time.time() - started:.0f}s", flush=True)

started = time.time()
doc_cols = "id,isin,source_type,title,url,publisher,published_at,retrieved_at,content_note,dedupe_key"
with connect() as c, c.transaction():
    c.execute("TRUNCATE chunks, documents")
    copy_rows(c, "documents", doc_cols.split(","), (clean(r) for r in src.execute(f"SELECT {doc_cols} FROM documents")))
    titles = dict(src.execute("SELECT id, title FROM documents"))
    rows = ((cid, doc, isin, idx, text.replace("\x00", ""), vector_literal(np.frombuffer(emb, dtype=np.float32)), titles.get(doc) or "")
            for cid, doc, isin, idx, text, emb in src.execute("SELECT id, doc_id, isin, idx, text, embedding FROM chunks"))
    c.execute("CREATE TEMP TABLE incoming (id BIGINT, doc_id BIGINT, isin TEXT, idx INTEGER, text TEXT, emb TEXT, title TEXT) ON COMMIT DROP")
    copy_rows(c, "incoming", ("id", "doc_id", "isin", "idx", "text", "emb", "title"), rows)
    c.execute("""INSERT INTO chunks (id, doc_id, isin, idx, text, embedding, tsv)
                 SELECT id, doc_id, isin, idx, text, emb::extensions.vector, to_tsvector('english', title || ' ' || text) FROM incoming""")
    # Imported rows carry their old ids, so move the id counters past them.
    c.execute("SELECT setval(pg_get_serial_sequence('documents', 'id'), COALESCE((SELECT MAX(id) FROM documents), 1))")
    c.execute("SELECT setval(pg_get_serial_sequence('chunks', 'id'), COALESCE((SELECT MAX(id) FROM chunks), 1))")
    counts = c.execute("SELECT (SELECT COUNT(*) FROM documents) AS docs, (SELECT COUNT(*) FROM chunks) AS chunks").fetchone()
    size = c.execute("SELECT pg_database_size(current_database()) / 1048576").fetchone()[0]
print(f"documents: {counts[0]:,}, chunks: {counts[1]:,} in {time.time() - started:.0f}s")
print(f"Supabase database size: {size} MB of the 500 MB free tier")
