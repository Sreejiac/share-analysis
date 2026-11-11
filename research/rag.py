"""Hybrid retrieval on Supabase: pgvector similarity plus Postgres full-text search, merged by reciprocal rank."""
import hashlib
import re
from datetime import datetime
from functools import lru_cache

import numpy as np

from .config import IST, MODEL_CACHE
from .db import connect

EMBED_MODEL = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding
    return TextEmbedding(EMBED_MODEL, cache_dir=str(MODEL_CACHE))


def embed_passages(texts: list[str]) -> list[np.ndarray]:
    return [np.asarray(v, dtype=np.float32) for v in _model().passage_embed(texts)]


def embed_query(text: str) -> np.ndarray:
    return np.asarray(next(iter(_model().query_embed([text]))), dtype=np.float32)


def vector_literal(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text.replace("\x00", "")).strip()  # Postgres rejects NUL bytes
    text = re.sub(r"\n{3,}", "\n\n", text)
    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = max(text.rfind("\n", start + size // 2, end), text.rfind(". ", start + size // 2, end))
            if cut > start:
                end = cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def dedupe_key(isin: str | None, source_type: str, url: str, text: str = "") -> str:
    return hashlib.sha256(f"{isin}|{source_type}|{url or text[:500]}".encode()).hexdigest()


def known_keys(isin: str | None) -> set[str]:
    """Keys already stored for a share, so callers can skip work before downloading or embedding."""
    with connect() as c:
        return {r[0] for r in c.execute("SELECT dedupe_key FROM documents WHERE isin IS NOT DISTINCT FROM %s", (isin,))}


def add_document(isin: str | None, source_type: str, title: str, url: str, publisher: str, published_at: str | None,
                 text: str, content_note: str = "", known: set[str] | None = None) -> bool:
    """Store and index one document in a single round trip. Returns False if empty or already held."""
    pieces = chunk_text(text)
    title = (title or "").replace("\x00", "")
    key = dedupe_key(isin, source_type, url, text)
    if not pieces or (known is not None and key in known):
        return False
    vectors = embed_passages([f"{title}\n{p}" for p in pieces])
    with connect() as c:
        cur = c.execute(
            """WITH d AS (
                   INSERT INTO documents (isin, source_type, title, url, publisher, published_at, retrieved_at, content_note, dedupe_key)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (dedupe_key) DO NOTHING RETURNING id)
               INSERT INTO chunks (doc_id, isin, idx, text, embedding, tsv)
               SELECT d.id, %s::text, x.idx, x.body, x.emb::extensions.vector, to_tsvector('english', %s::text || ' ' || x.body)
               FROM d, unnest(%s::int[], %s::text[], %s::text[]) AS x(idx, body, emb)""",
            (isin, source_type, title, url, publisher, published_at, datetime.now(IST).isoformat(timespec="seconds"),
             content_note, key, isin, title, list(range(len(pieces))), pieces, [vector_literal(v) for v in vectors]))
        added = cur.rowcount > 0
    if known is not None:
        known.add(key)
    return added


def keyword_query(query: str) -> str:
    """Any-word match, as a to_tsquery expression built only from word characters."""
    return " | ".join(re.findall(r"\w{2,}", query)[:30])


def search(isin: str, query: str, k: int = 14, per_doc: int = 3) -> list[dict]:
    """Search this share's documents plus general uploads (those saved with no share attached)."""
    args = {"isin": isin, "vec": vector_literal(embed_query(query)), "tsq": keyword_query(query)}
    with connect() as c:
        ranked = c.execute(
            """(SELECT id, row_number() OVER (ORDER BY embedding OPERATOR(extensions.<=>) %(vec)s::extensions.vector) AS pos
                FROM chunks WHERE isin = %(isin)s OR isin IS NULL ORDER BY pos LIMIT 100)
               UNION ALL
               (SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC, id) AS pos
                FROM chunks, to_tsquery('english', %(tsq)s) AS q
                WHERE (isin = %(isin)s OR isin IS NULL) AND tsv @@ q ORDER BY pos LIMIT 100)""", args).fetchall()
        fused: dict[int, float] = {}
        for r in ranked:
            fused[r["id"]] = fused.get(r["id"], 0.0) + 1 / (59 + r["pos"])
        best = sorted(fused, key=lambda i: (-fused[i], i))[:90]
        if not best:
            return []
        rows = c.execute(
            """SELECT ch.id, ch.text, d.id AS doc_id, d.source_type, d.title, d.url, d.publisher,
                      d.published_at, d.retrieved_at, d.content_note
               FROM chunks ch JOIN documents d ON d.id = ch.doc_id WHERE ch.id = ANY(%s)""", (best,)).fetchall()
    by_id = {r["id"]: r for r in rows}
    out, seen = [], {}
    for cid in best:
        r = by_id.get(cid)
        if r is None or seen.get(r["doc_id"], 0) >= per_doc:
            continue
        seen[r["doc_id"]] = seen.get(r["doc_id"], 0) + 1
        out.append(dict(r))
        if len(out) >= k:
            break
    return out


def corpus_summary() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(
            """SELECT source_type, COUNT(*) AS documents, MAX(retrieved_at) AS last_retrieved
               FROM documents GROUP BY source_type ORDER BY source_type""")]
