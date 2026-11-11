"""Fetch per-company documents into the RAG store. Every unavailable source is reported as a gap."""
import html
import io
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus, urlparse

import feedparser
import requests
from pypdf import PdfReader

from . import rag
from .config import IST, USER_AGENT, YOUTUBE_API_KEY
from .db import connect

TTL_HOURS = 6
KEY_FILINGS = re.compile(r"result|outcome of board|presentation|transcript|credit rating|press release|"
                         r"acquisition|fraud|default|resignation|penalt|litigation|order", re.I)


def clean_name(name: str) -> str:
    n = re.sub(r"\b(limited|ltd|pvt|private)\b\.?", " ", name, flags=re.I)
    return re.sub(r"\s+", " ", n).strip(" .")


def _strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def _pdf_text(raw: bytes, max_pages: int = 40) -> str:
    reader = PdfReader(io.BytesIO(raw))
    return "\n".join((p.extract_text() or "") for p in reader.pages[:max_pages])


def fetch_nse_filings(inst: dict) -> str | None:
    sym = inst.get("nse_symbol")
    if not sym:
        return ("BSE-only listing: exchange filings not retrieved, because the BSE announcements API "
                "refuses automated requests (HTTP 403 when tested 2026-11-09).")
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json,text/html", "Accept-Language": "en-US,en;q=0.9"})
    s.get("https://www.nseindia.com/", timeout=25)
    today = date.today()
    r = s.get("https://www.nseindia.com/api/corporate-announcements",
              params={"index": "equities", "symbol": sym, "from_date": f"{today - timedelta(days=150):%d-%m-%Y}", "to_date": f"{today:%d-%m-%Y}"},
              headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements"}, timeout=30)
    if r.status_code != 200:
        return f"NSE announcements returned HTTP {r.status_code}."
    items = r.json()[:60]
    pdfs, gaps = 0, 0
    for it in items:
        desc, body, url = it.get("desc") or "Announcement", it.get("attchmntText") or "", it.get("attchmntFile") or ""
        when = datetime.strptime(it["an_dt"], "%d-%b-%Y %H:%M:%S").date().isoformat() if it.get("an_dt") else None
        text, note = body, "Exchange announcement summary."
        if pdfs < 5 and url.lower().endswith(".pdf") and urlparse(url).hostname == "nsearchives.nseindia.com" and KEY_FILINGS.search(f"{desc} {body}"):
            try:
                resp = s.get(url, timeout=40)
                extracted = _pdf_text(resp.content) if resp.status_code == 200 else ""
                pdfs += 1
                if extracted.strip():
                    text, note = f"{body}\n{extracted}", "Exchange filing with PDF text."
                else:
                    gaps += 1
            except Exception:  # corrupt or scanned PDFs still leave the summary indexed
                gaps += 1
        rag.add_document(inst["isin"], "filing", desc, url or f"nse:{sym}:{it.get('seq_id')}", "NSE corporate announcement", when, f"{desc}. {text}", note)
    return f"{gaps} key filing PDF(s) had no extractable text (possibly scanned)." if gaps else None


def fetch_news(inst: dict) -> str | None:
    name = clean_name(inst["name"])
    url = f"https://news.google.com/rss/search?q={quote_plus(chr(34) + name + chr(34) + ' share')}+when:45d&hl=en-IN&gl=IN&ceid=IN:en"
    feed = feedparser.parse(url, agent=USER_AGENT)
    if feed.get("status") != 200:
        return f"Google News RSS returned status {feed.get('status')}."
    lead = name.split()[0].lower()
    kept = 0
    for e in feed.entries[:30]:
        if lead not in e.title.lower():
            continue
        src = (e.get("source") or {}).get("title", "Unknown publisher")
        when = datetime(*e.published_parsed[:3]).date().isoformat() if e.get("published_parsed") else None
        rag.add_document(inst["isin"], "news", e.title, e.link, src, when, f"{e.title}. {_strip_tags(e.get('summary'))}",
                         "Headline and feed summary only; full article not retrieved.")
        kept += 1
    return None if kept else "No matching news found in the last 45 days."


def fetch_youtube(inst: dict) -> str | None:
    if not YOUTUBE_API_KEY:
        return "YouTube not searched: YOUTUBE_API_KEY is not set."
    since = (datetime.now(IST) - timedelta(days=90)).strftime("%Y-%m-%dT00:00:00Z")
    r = requests.get("https://www.googleapis.com/youtube/v3/search", timeout=25, params={
        "part": "snippet", "type": "video", "maxResults": 6, "order": "relevance", "publishedAfter": since,
        "q": f"{clean_name(inst['name'])} share analysis", "key": YOUTUBE_API_KEY})
    if r.status_code != 200:
        return f"YouTube search returned HTTP {r.status_code}."
    from youtube_transcript_api import YouTubeTranscriptApi
    api, missing, items = YouTubeTranscriptApi(), 0, r.json().get("items", [])
    for it in items:
        vid, sn = it["id"]["videoId"], it["snippet"]
        try:
            text = " ".join(s.text for s in api.fetch(vid, languages=["en", "en-IN", "hi"]))
            note = "Opinion. Transcript retrieved; claims are unverified unless matched to a filing."
        except Exception:  # transcripts are frequently disabled or blocked
            text, note = sn.get("description", ""), "Opinion. Title and description only; transcript unavailable."
            missing += 1
        rag.add_document(inst["isin"], "youtube", html.unescape(sn["title"]), f"https://www.youtube.com/watch?v={vid}",
                         sn.get("channelTitle", "YouTube"), sn.get("publishedAt", "")[:10], f"{html.unescape(sn['title'])}. {text}", note)
    if not items:
        return "No recent YouTube videos found."
    return f"Transcript unavailable for {missing} of {len(items)} videos." if missing else None


FETCHERS = {"filing": fetch_nse_filings, "news": fetch_news, "youtube": fetch_youtube}


def ingest(inst: dict, force: bool = False) -> dict[str, str]:
    """Refresh stale sources for a share and return current data gaps by source."""
    gaps, now = {}, datetime.now(IST)
    for kind, fn in FETCHERS.items():
        with connect() as c:
            row = c.execute("SELECT fetched_at, gap FROM ingest_log WHERE isin=? AND source_type=?", (inst["isin"], kind)).fetchone()
        if row and not force and now - datetime.fromisoformat(row["fetched_at"]) < timedelta(hours=TTL_HOURS):
            gap = row["gap"]
        else:
            try:
                gap = fn(inst)
            except Exception as e:  # one source failing must not block the analysis; type only, as URLs can carry keys
                gap = f"{kind} retrieval failed ({type(e).__name__})."
            with connect() as c:
                c.execute("INSERT OR REPLACE INTO ingest_log VALUES (?,?,?,?)", (inst["isin"], kind, now.isoformat(), gap))
        if gap:
            gaps[kind] = gap
    return gaps


def add_upload(isin: str | None, filename: str, raw: bytes, title: str, published_at: str | None) -> tuple[bool, str]:
    text = _pdf_text(raw, max_pages=400) if filename.lower().endswith(".pdf") else raw.decode("utf-8", errors="ignore")
    if not text.strip():
        return False, "No extractable text; the file may be a scanned PDF."
    added = rag.add_document(isin, "upload", title or filename, f"upload:{filename}:{hash(text)}", "User upload", published_at, text, "Supplied by the user.")
    return added, "Added to the knowledge base." if added else "This file is already in the knowledge base."
