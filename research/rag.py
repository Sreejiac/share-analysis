"""Hybrid retrieval: local embeddings plus BM25 keyword search, merged by reciprocal rank."""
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


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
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


def add_document(isin: str | None, source_type: str, title: str, url: str, publisher: str,
                 published_at: str | None, text: str, content_note: str = "") -> bool:
    """Store and index one document. Returns False if empty or already held."""
    pieces = chunk_text(text)
    if not pieces:
        return False
    key = hashlib.sha256(f"{isin}|{source_type}|{url or text[:500]}".encode()).hexdigest()
    with connect() as c:
        if c.execute("SELECT 1 FROM documents WHERE dedupe_key=?", (key,)).fetchone():
            return False
    vectors = embed_passages([f"{title}\n{p}" for p in pieces])
    with connect() as c:
        doc_id = c.execute(
            """INSERT INTO documents (isin,source_type,title,url,publisher,published_at,retrieved_at,content_note,dedupe_key)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (isin, source_type, title, url, publisher, published_at,
             datetime.now(IST).isoformat(timespec="seconds"), content_note, key),
        ).lastrowid
        for i, (p, v) in enumerate(zip(pieces, vectors)):
            cid = c.execute("INSERT INTO chunks (doc_id,isin,idx,text,embedding) VALUES (?,?,?,?,?)",
                            (doc_id, isin, i, p, v.tobytes())).lastrowid
            c.execute("INSERT INTO chunks_fts (rowid,text) VALUES (?,?)", (cid, f"{title} {p}"))
    return True


def _fts_query(q: str) -> str:
    return " OR ".join(f'"{t}"' for t in re.findall(r"\w{2,}", q)[:30])


def search(isin: str, query: str, k: int = 14, per_doc: int = 3) -> list[dict]:
    """Search this share's documents plus general uploads (those saved with no share attached)."""
    with connect() as c:
        rows = c.execute(
            """SELECT ch.id, ch.text, ch.embedding, d.id AS doc_id, d.source_type, d.title, d.url, d.publisher,
                      d.published_at, d.retrieved_at, d.content_note
               FROM chunks ch JOIN documents d ON d.id = ch.doc_id WHERE ch.isin = ? OR ch.isin IS NULL""",
            (isin,),
        ).fetchall()
        if not rows:
            return []
        allowed = {r["id"] for r in rows}
        fts = _fts_query(query)
        keyword = [r[0] for r in c.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 400", (fts,))
            if r[0] in allowed] if fts else []
    matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
    scores = matrix @ embed_query(query)
    semantic = [rows[i]["id"] for i in np.argsort(-scores)[:100]]
    fused: dict[int, float] = {}
    for ranking in (semantic, keyword):
        for rank, cid in enumerate(ranking):
            fused[cid] = fused.get(cid, 0.0) + 1 / (60 + rank)
    by_id = {r["id"]: r for r in rows}
    out, seen = [], {}
    for cid in sorted(fused, key=fused.get, reverse=True):
        r = by_id[cid]
        if seen.get(r["doc_id"], 0) >= per_doc:
            continue
        seen[r["doc_id"]] = seen.get(r["doc_id"], 0) + 1
        out.append({key: r[key] for key in r.keys() if key != "embedding"})
        if len(out) >= k:
            break
    return out


def corpus_summary() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(
            """SELECT source_type, COUNT(*) AS documents, MAX(retrieved_at) AS last_retrieved
               FROM documents GROUP BY source_type ORDER BY source_type""")]
