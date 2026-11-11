"""Official NSE/BSE end-of-day files: build the share universe and resolve searches."""
import io
import re
import time
import zipfile
from datetime import date, timedelta

import pandas as pd
import requests
from rapidfuzz import fuzz, process

from .config import USER_AGENT
from .db import connect

NSE_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d}_F_0000.csv.zip"
BSE_URL = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d}_F_0000.CSV"
NSE_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}
# F/G debt, E/IF/P/R non-ordinary segments are excluded.
BSE_GROUPS = {"A", "B", "T", "X", "XT", "M", "MT", "Z", "MS"}
NON_SHARE_NAME = re.compile(r"\b(?:REIT|INVIT|INFRASTRUCTURE TRUST|ETF)\b", re.I)


def _get(url: str) -> bytes | None:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.bseindia.com/"}
    r = requests.get(url, headers=headers, timeout=40)
    # Exchanges can answer 200 with an HTML page before a day's file is published.
    is_file = r.content[:2] == b"PK" or r.content.lstrip(b"\xef\xbb\xbf")[:6] == b"TradDt"
    return r.content if r.status_code == 200 and is_file else None


def parse_nse(raw: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        df = pd.read_csv(z.open(z.namelist()[0]), dtype={"FinInstrmId": str})
    return df[df["SctySrs"].isin(NSE_SERIES)]


def parse_bse(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), dtype={"FinInstrmId": str})
    return df[df["SctySrs"].isin(BSE_GROUPS)]


def latest_bhavcopy(url: str, parser, today: date, max_back: int = 8) -> tuple[pd.DataFrame | None, date | None]:
    """Walk back from today to the most recent published file (covers weekends and holidays)."""
    for back in range(max_back):
        d = today - timedelta(days=back)
        if d.weekday() >= 5:
            continue
        try:
            raw = _get(url.format(d=d.strftime("%Y%m%d")))
        except requests.RequestException:
            continue
        if raw:
            return parser(raw), d
    return None, None


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[df["ISIN"].astype(str).str.startswith("INE")]
    df = df[~df["TckrSymb"].astype(str).str.contains(r"-RE\d*$")]  # rights entitlements are not shares
    return df[~df["FinInstrmNm"].astype(str).str.contains(NON_SHARE_NAME)]


def merge_exchanges(nse: pd.DataFrame | None, bse: pd.DataFrame | None) -> pd.DataFrame:
    """One row per ISIN; NSE is the primary price when a share trades on both exchanges."""
    empty = pd.DataFrame(columns=["ISIN", "TckrSymb", "FinInstrmId", "SctySrs", "FinInstrmNm", "ClsPric"])
    n = _clean(nse) if nse is not None else empty
    b = _clean(bse) if bse is not None else empty
    n = n.drop_duplicates("ISIN").set_index("ISIN")
    b = b.drop_duplicates("ISIN").set_index("ISIN")
    out = pd.DataFrame(index=n.index.union(b.index))
    out["nse_symbol"] = n["TckrSymb"]
    out["nse_series"] = n["SctySrs"]
    out["bse_code"] = b["FinInstrmId"]
    out["bse_symbol"] = b["TckrSymb"]
    out["bse_group"] = b["SctySrs"]
    out["name"] = n["FinInstrmNm"].reindex(out.index).fillna(b["FinInstrmNm"].reindex(out.index))
    out["close"] = pd.to_numeric(n["ClsPric"].reindex(out.index), errors="coerce").fillna(
        pd.to_numeric(b["ClsPric"].reindex(out.index), errors="coerce")
    )
    out = out.astype(object).where(out.notna(), None)
    return out.rename_axis("isin").reset_index()


def _has(row, key: str) -> bool:
    """True only for a real value: rows read through pandas carry NaN for missing fields."""
    value = row.get(key)
    return value is not None and not pd.isna(value) and value != ""


def yahoo_ticker(row) -> str | None:
    if _has(row, "nse_symbol"):
        return f"{row['nse_symbol']}.NS"
    return f"{row['bse_code']}.BO" if _has(row, "bse_code") else None


def exchange_label(row) -> str:
    return "+".join(x for x, k in (("NSE", "nse_symbol"), ("BSE", "bse_code")) if _has(row, k)) or "?"


def save_instruments(df: pd.DataFrame, price_date: str) -> None:
    with connect() as c:
        c.cursor().executemany(
            """INSERT INTO instruments (isin,name,nse_symbol,nse_series,bse_code,bse_symbol,bse_group,close,price_date)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT(isin) DO UPDATE SET name=excluded.name, nse_symbol=excluded.nse_symbol,
               nse_series=excluded.nse_series, bse_code=excluded.bse_code, bse_symbol=excluded.bse_symbol,
               bse_group=excluded.bse_group, close=excluded.close, price_date=excluded.price_date""",
            [(r.isin, r.name, r.nse_symbol, r.nse_series, r.bse_code, r.bse_symbol, r.bse_group, r.close, price_date)
             for r in df.itertuples(index=False)],
        )
    _instrument_cache["at"] = 0.0


_instrument_cache: dict = {"at": 0.0, "rows": []}


def instruments() -> list[dict]:
    """All listed shares, held in memory for 10 minutes so each search avoids a database round trip."""
    if not _instrument_cache["rows"] or time.monotonic() - _instrument_cache["at"] > 600:
        with connect() as c:
            _instrument_cache["rows"] = [dict(r) for r in c.execute("SELECT * FROM instruments")]
        _instrument_cache["at"] = time.monotonic()
    return _instrument_cache["rows"]


def _norm(s: str) -> str:
    s = re.sub(r"\b(limited|ltd|pvt|private|the)\b\.?", " ", str(s).lower())
    return re.sub(r"[^a-z0-9&]+", " ", s).strip()


def search(query: str, limit: int = 8) -> list[dict]:
    """Exact ticker, BSE code or ISIN wins outright; otherwise fuzzy match on company name."""
    q = query.strip()
    if not q:
        return []
    rows = instruments()
    u = q.upper()
    exact = [r for r in rows if u in (r["nse_symbol"], r["bse_symbol"], r["bse_code"], r["isin"])]
    if exact:
        return exact
    names = {i: _norm(r["name"]) for i, r in enumerate(rows)}
    hits = process.extract(_norm(q), names, scorer=fuzz.WRatio, limit=limit, score_cutoff=80)
    return [rows[h[2]] for h in hits]
