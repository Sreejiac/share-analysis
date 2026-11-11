"""Official daily bars from NSE and BSE bhavcopy files, stored in Supabase."""
import logging
import re
import time
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from . import universe as uni
from .config import USER_AGENT
from .db import connect, copy_rows, read_copy, read_df

log = logging.getLogger("bars")
SOURCES = {"NSE": (uni.NSE_URL, uni.parse_nse), "BSE": (uni.BSE_URL, uni.parse_bse)}
BAR_COLUMNS = ("exchange", "code", "date", "isin", "open", "high", "low", "close", "volume")
STANDARD_SPLITS = (2, 2.5, 3, 4, 5, 10, 20)
RE_FACE = re.compile(r"from\s+(?:rs|re)\.?\s*([\d.]+).*?to\s+(?:rs|re)\.?\s*([\d.]+)", re.I)
RE_BONUS = re.compile(r"bonus\s+(\d+)\s*:\s*(\d+)", re.I)
MARK_FILE = """INSERT INTO bar_files VALUES (%s, %s, %s)
               ON CONFLICT (exchange, date) DO UPDATE SET status = excluded.status"""


def action_factor(subject: str) -> float | None:
    """Multiplier for prices before the ex-date, or None if not a share-count change."""
    if re.search(r"split|sub-?division|consolidat", subject, re.I) and (m := RE_FACE.search(subject)):
        old, new = float(m[1]), float(m[2])
        return new / old if old > 0 and new > 0 else None
    if m := RE_BONUS.search(subject):
        new, held = int(m[1]), int(m[2])
        return held / (new + held) if new + held > 0 and held > 0 else None
    return None


def fetch_actions(start: date, end: date) -> int:
    """Store split, bonus and consolidation events from NSE's corporate-actions feed."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json,text/html", "Accept-Language": "en-US,en;q=0.9"})
    s.get("https://www.nseindia.com/", timeout=25)
    r = s.get("https://www.nseindia.com/api/corporates-corporateActions",
              params={"index": "equities", "from_date": f"{start:%d-%m-%Y}", "to_date": f"{end:%d-%m-%Y}"},
              headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions"}, timeout=60)
    r.raise_for_status()
    rows = []
    for it in r.json():
        factor = action_factor(it.get("subject") or "")
        if factor and it.get("exDate") not in (None, "-"):
            ex = datetime.strptime(it["exDate"], "%d-%b-%Y").date().isoformat()
            rows.append((it["symbol"], it.get("isin"), ex, it["subject"], factor))
    rows = list({(r[0], r[2], r[3]): r for r in rows}.values())
    if rows:
        with connect() as c:
            c.cursor().executemany(
                """INSERT INTO corp_actions VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (symbol, ex_date, subject) DO UPDATE SET isin = excluded.isin, factor = excluded.factor""", rows)
    return len(rows)


def adjust(d: pd.DataFrame, actions: dict[pd.Timestamp, float]) -> tuple[pd.DataFrame, dict]:
    """Back-adjust for splits and bonuses. An action applies only if the real price move agrees with it."""
    prev = d["close"].shift()
    observed = d["close"] / prev
    factors = pd.Series(1.0, index=d.index)
    for ex, fac in actions.items():
        later = d.index[(d.index >= ex) & (d.index <= ex + pd.Timedelta(days=7))]
        if len(later) and fac * 0.6 <= observed[later[0]] <= fac * 1.6:
            factors[later[0]] = fac
    inferred = 0
    changed = d["isin"].ne(d["isin"].shift()) & d["isin"].shift().notna()
    for ts in d.index[changed & (observed < 0.75) & (factors == 1.0)]:
        n = min(STANDARD_SPLITS, key=lambda k: abs(observed[ts] * k - 1))
        if abs(observed[ts] * n - 1) < 0.2:
            factors[ts] = 1 / n
            inferred += 1
    cum = factors[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    out = pd.DataFrame({"Open": d["open"] * cum, "High": d["high"] * cum, "Low": d["low"] * cum,
                        "Close": d["close"] * cum, "Volume": d["volume"] / cum})
    # Price bands make a one-day move this large very unlikely without a corporate action.
    ret = out["Close"].pct_change()
    return out, {"inferred": inferred, "gap": bool(((ret < -0.4) | (ret > 0.6)).any()), "applied": int((factors != 1.0).sum())}


def load_adjusted() -> dict[tuple[str, str], tuple[pd.DataFrame, dict]]:
    """Adjusted series for every code. BSE lines reuse NSE's action through the shared ISIN."""
    b = read_copy(f"SELECT {', '.join(BAR_COLUMNS)} FROM daily_bars",
                  dtype={"exchange": str, "code": str, "isin": str}, parse_dates=["date"])
    ca = read_df("SELECT symbol, isin, ex_date, factor FROM corp_actions")
    ca["ex_date"] = pd.to_datetime(ca["ex_date"])
    if b.empty:
        return {}
    b = b.sort_values(["exchange", "code", "date"])
    by_nse: dict[str, dict] = {}
    for sym, g in ca.groupby("symbol"):
        by_nse[sym] = g.groupby("ex_date")["factor"].prod().to_dict()
    nse_isins = b[b["exchange"] == "NSE"].groupby("isin")["code"].last().to_dict()
    out = {}
    for (ex, code), d in b.groupby(["exchange", "code"], sort=False):
        d = d.set_index("date")
        sym = code if ex == "NSE" else next((nse_isins[i] for i in reversed(d["isin"].unique().tolist()) if i in nse_isins), None)
        out[(ex, code)] = adjust(d, by_nse.get(sym, {}))
    return out


def store_file(exchange: str, df: pd.DataFrame, day: date) -> int:
    """NSE is keyed by symbol and BSE by scrip code; both survive the ISIN change a split causes."""
    code = df["TckrSymb"] if exchange == "NSE" else df["FinInstrmId"]
    frame = pd.DataFrame({
        "exchange": exchange, "code": code.astype(str), "date": day.isoformat(), "isin": df["ISIN"].astype(str),
        "open": df["OpnPric"], "high": df["HghPric"], "low": df["LwPric"], "close": df["ClsPric"],
        "volume": df["TtlTradgVol"],
    }).drop_duplicates(["exchange", "code", "date"])
    frame = frame.astype(object).where(frame.notna(), None)
    with connect() as c, c.transaction():
        c.execute("DELETE FROM daily_bars WHERE exchange = %s AND date = %s", (exchange, day))
        copy_rows(c, "daily_bars", BAR_COLUMNS, frame.itertuples(index=False, name=None))
        c.execute(MARK_FILE, (exchange, day.isoformat(), "ok"))
    return len(frame)


def prune(today: date, keep_days: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM daily_bars WHERE date < %s", (today - timedelta(days=keep_days),))


def backfill(today: date, days: int = 430, pause: float = 0.4) -> dict[str, int]:
    """Fetch each missing weekday file. A date with no file counts as a holiday once it is 3 days old."""
    with connect() as c:
        done = {(r[0], r[1]) for r in c.execute("SELECT exchange, date FROM bar_files")}
    counts = {"NSE": 0, "BSE": 0}
    for back in range(days, -1, -1):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        for exchange, (url, parser) in SOURCES.items():
            if (exchange, day.isoformat()) in done:
                continue
            try:
                raw = uni._get(url.format(d=day.strftime("%Y%m%d")))
            except Exception as e:  # a transient network error must leave the date retryable
                log.warning("%s %s failed: %s", exchange, day, type(e).__name__)
                continue
            if raw:
                store_file(exchange, parser(raw), day)
                counts[exchange] += 1
            elif back >= 3:
                with connect() as c:
                    c.execute(MARK_FILE, (exchange, day.isoformat(), "none"))
            time.sleep(pause)
        if back % 20 == 0:
            log.info("backfill reached %s: %s", day, counts)
    return counts
