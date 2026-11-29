"""Daily job: build the dated snapshot of shares at or under the price cap."""
import io
import json
import logging
import time as _time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pandas as pd
import requests
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from . import bars
from . import indicators as ind
from . import universe as uni
from .config import (BAR_KEEP_DAYS, IST, IT_SECTOR, MARKET_BENCHMARK, PRICE_CAP, ROWS_IT_SECTOR, ROWS_PER_SECTOR,
                     SECTOR_BENCHMARKS, SNAPSHOT_DIR, SNAPSHOT_KEEP_DAYS, UNCLASSIFIED, USER_AGENT)
from .db import connect, copy_rows, read_df

log = logging.getLogger("refresh")
CR = 1e7


def download(tickers: list[str], period: str = "2y", batch: int = 150) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(tickers), batch):
        part = tickers[i:i + batch]
        try:
            raw = yf.download(part, period=period, auto_adjust=True, progress=False, threads=True,
                              group_by="ticker", timeout=30)
        except Exception as e:  # yfinance raises many transport types; one bad batch must not end the run
            log.warning("batch %s failed: %s", i, e)
            continue
        for t in part:
            if t in raw.columns.get_level_values(0):
                df = raw[t].dropna(subset=["Close"])
                if not df.empty:
                    out[t] = df.tz_localize(None) if df.index.tz is not None else df
        log.info("prices %s/%s", min(i + batch, len(tickers)), len(tickers))
        _time.sleep(1)
    return out


def _fetch_meta(item: tuple[str, str]) -> tuple[str, dict | None, bool]:
    isin, ticker = item
    try:
        return isin, yf.Ticker(ticker).info, False
    except YFRateLimitError:
        return isin, None, True
    except Exception:  # missing metadata is shown as a coverage flag
        return isin, None, False


def update_meta(pending: list[tuple[str, str]], budget_s: float) -> int:
    """Fill sector and market cap gently, strongest performers first. Progress persists across days."""
    stamp, done, start, limited = datetime.now(IST).isoformat(timespec="seconds"), 0, _time.monotonic(), 0
    with ThreadPoolExecutor(2) as pool, connect() as c:
        i = 0
        while i < len(pending) and _time.monotonic() - start < budget_s and limited < 3:
            results = list(pool.map(_fetch_meta, pending[i:i + 4]))
            for isin, info, _ in results:
                if info and (info.get("sector") or info.get("marketCap")):
                    c.execute("UPDATE instruments SET sector=%s, industry=%s, market_cap=%s, meta_updated=%s WHERE isin=%s",
                              (info.get("sector"), info.get("industry"), info.get("marketCap"), stamp, isin))
                    done += 1
            if any(hit for *_, hit in results):
                limited += 1
                log.warning("Yahoo rate limit reached; pausing")
                _time.sleep(90)
                continue  # same batch again
            i += 4
            _time.sleep(1.5)
    return done


def risk_flags(row: dict, m: dict) -> list[str]:
    f = []
    t = m.get("turnover_cr")
    if t is None or t < 0.1:
        f.append("Very low liquidity")
    elif t < 1:
        f.append("Low liquidity")
    if m.get("zero_days", 0) >= 0.2:
        f.append("Frequently untraded")
    if (m.get("vol") or 0) > 0.7:
        f.append("High volatility")
    mc = row.get("mcap_cr")
    if mc is None:
        f.append("Market cap unknown")
    elif mc < 500:
        f.append("Micro-cap")
    elif mc < 5000:
        f.append("Small-cap")
    if row.get("close", 999) < 10:
        f.append("Penny price")
    if row.get("nse_series") in ("BE", "BZ") or row.get("bse_group") in ("T", "XT", "MT"):
        f.append("Trade-to-trade segment")
    if row.get("nse_series") in ("SM", "ST") or row.get("bse_group") in ("M", "MT", "MS"):
        f.append("SME board")
    if row.get("bse_group") == "Z":
        f.append("BSE Z group")
    if not row.get("nse_symbol") or not row.get("sector"):
        f.append("Limited coverage")
    if m.get("gap"):
        f.append("Unexplained price gap: not ranked")
    if m.get("inferred"):
        f.append("Split ratio inferred")
    if (m.get("ret") or 0) > 3:  # above +300%: often thin trading rather than business change
        f.append("Extreme return: verify")
    return f


def metrics(df: pd.DataFrame, bench: pd.Series | None, price_date: pd.Timestamp, close: float) -> dict:
    """Trim to the bhavcopy date so a mid-session rerun cannot mix in a partial bar."""
    df = df[df.index <= price_date]
    c, last60 = df["Close"], df.tail(60)
    turnover = (c * df["Volume"]).tail(20).median() / CR
    last_px = float(c.iloc[-1]) if len(c) else None
    sig = ind.bullish_signals(df, bench)
    return {
        "ret": ind.trailing_return(c), "vol": ind.annual_vol(c),
        "turnover_cr": None if pd.isna(turnover) else float(turnover),
        "zero_days": float((last60["Volume"].fillna(0) == 0).mean()) if len(last60) else 1.0,
        "mismatch": bool(c.index[-1] == price_date and last_px and abs(last_px / close - 1) > 0.03) if len(c) else False,
        "signals": sig, "bear": ind.bearish_signals(df, bench),
    }


def select_display(df: pd.DataFrame) -> pd.DataFrame:
    """Equal slots per sector, fewer for IT. Selection never alters the overall rank or order."""
    ranked = df[df["under_cap"] & df["ret_1y"].notna()]
    parts = [g.sort_values("ret_1y", ascending=False).head(ROWS_IT_SECTOR if s == IT_SECTOR else ROWS_PER_SECTOR)
             for s, g in ranked.groupby("sector", sort=True)]
    return pd.concat(parts) if parts else ranked.head(0)


INDEX_LIST_URL = "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv"
INDUSTRY_TO_SECTOR = {
    "Capital Goods": "Industrials", "Construction": "Industrials", "Services": "Industrials", "Diversified": "Industrials",
    "Financial Services": "Financial Services", "Healthcare": "Healthcare",
    "Automobile and Auto Components": "Consumer Cyclical", "Consumer Services": "Consumer Cyclical",
    "Consumer Durables": "Consumer Cyclical", "Textiles": "Consumer Cyclical",
    "Fast Moving Consumer Goods": "Consumer Defensive",
    "Chemicals": "Basic Materials", "Metals & Mining": "Basic Materials",
    "Construction Materials": "Basic Materials", "Forest Materials": "Basic Materials",
    "Information Technology": "Technology", "Power": "Utilities", "Utilities": "Utilities", "Realty": "Real Estate",
    "Oil Gas & Consumable Fuels": "Energy", "Telecommunication": "Communication Services",
    "Media Entertainment & Publication": "Communication Services",
}


def apply_index_sectors() -> int:
    """Official industry labels for Nifty Total Market members. Runs after Yahoo so these take priority."""
    r = requests.get(INDEX_LIST_URL, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    d = pd.read_csv(io.BytesIO(r.content))
    rows = [(INDUSTRY_TO_SECTOR[x.Industry], x.Industry, x.isin) for x in d.rename(columns={"ISIN Code": "isin"}).itertuples() if x.Industry in INDUSTRY_TO_SECTOR]
    with connect() as c:
        c.cursor().executemany("UPDATE instruments SET sector=%s, industry=%s WHERE isin=%s", rows)
    return len(rows)


def _no_actions() -> bool:
    with connect() as c:
        return c.execute("SELECT COUNT(*) FROM corp_actions").fetchone()[0] == 0


def choose_series(series: dict, row: dict):
    """NSE is primary; use BSE when it is the only line or has clearly longer history."""
    nse = series.get(("NSE", row["nse_symbol"])) if row.get("nse_symbol") else None
    bse = series.get(("BSE", row["bse_code"])) if row.get("bse_code") else None
    if nse is None or (bse is not None and len(bse[0]) >= len(nse[0]) + 60):
        return bse if bse is not None else nse
    return nse


def run_refresh(meta_budget_s: float = 900) -> dict:
    started = datetime.now(IST)
    snapshot_date, notes = started.date().isoformat(), []
    bars.backfill(started.date(), days=10, pause=0.2)
    try:
        bars.fetch_actions(started.date() - timedelta(days=430 if _no_actions() else 30), started.date() + timedelta(days=3))
    except Exception as e:  # stored actions still apply; a missed new one surfaces as an unranked price gap
        notes.append(f"NSE corporate actions not updated ({type(e).__name__}).")
    nse, nse_d = uni.latest_bhavcopy(uni.NSE_URL, uni.parse_nse, started.date())
    bse, bse_d = uni.latest_bhavcopy(uni.BSE_URL, uni.parse_bse, started.date())
    for name, d in (("NSE", nse_d), ("BSE", bse_d)):
        notes.append(f"{name} bhavcopy: {d}" if d else f"{name} bhavcopy unavailable")
    if nse is None and bse is None:
        return _finish(snapshot_date, started, None, "failed", notes)
    price_day = max(d for d in (nse_d, bse_d) if d)
    if nse_d != bse_d:
        notes.append("Exchange files have different dates.")
    price_date = pd.Timestamp(price_day)
    all_shares = uni.merge_exchanges(nse, bse)
    uni.save_instruments(all_shares, price_day.isoformat())

    with connect() as c:
        members = {r[0] for r in c.execute("SELECT isin FROM list_members")}
    inst = read_df("SELECT * FROM instruments")
    inst = inst[inst["isin"].isin(all_shares["isin"])].astype(object)
    inst = inst.where(inst.notna(), None)
    work = inst[(inst["close"] <= PRICE_CAP) | inst["isin"].isin(members)].copy()
    work["yahoo"] = [uni.yahoo_ticker(r) for r in work.to_dict("records")]
    work = work[work["yahoo"].notna()]
    notes.append(f"{len(all_shares)} listed ordinary shares; {int((work['close'] <= PRICE_CAP).sum())} at or under Rs {PRICE_CAP:.0f}.")

    bench_t = [MARKET_BENCHMARK[0]] + sorted({v[0] for v in SECTOR_BENCHMARKS.values()})
    benches = {t: d["Close"] for t, d in download(bench_t, batch=30).items()}
    nifty = benches.get(MARKET_BENCHMARK[0])
    if nifty is None:
        notes.append("Nifty 500 benchmark unavailable.")
    nifty = nifty[nifty.index <= price_date] if nifty is not None else None
    nifty_1y = ind.trailing_return(nifty) if nifty is not None else None
    series = bars.load_adjusted()
    computed, inferred, gapped = {}, 0, 0
    for r in work.to_dict("records"):
        pick = choose_series(series, r)
        if pick is None or pick[0][pick[0].index <= price_date].empty:
            continue
        df, info = pick
        m = metrics(df, nifty, price_date, r["close"])
        m["inferred"], m["gap"] = info["inferred"] > 0, info["gap"]
        inferred += m["inferred"]
        if m["gap"]:  # an unexplained jump would produce a false return, so it is not ranked
            m["ret"] = None
            gapped += 1
        computed[r["isin"]] = m
    missing = len(work) - len(computed)
    notes.append(f"Official price history for {len(computed)} of {len(work)} shares; {missing} had none on the file date.")
    notes.append(f"{gapped} shares not ranked because of an unexplained price gap; {inferred} used an inferred split ratio.")
    stale_before = (started - timedelta(days=30)).isoformat()
    stale = work["meta_updated"].isna() | (work["meta_updated"].astype(str) < stale_before)
    need = work[stale & work["isin"].isin(list(computed))].copy()
    need["blank"] = need["sector"].isna()
    need["ret"] = need["isin"].map(lambda i: computed[i]["ret"] if computed[i]["ret"] is not None else -9.0)
    need = need.sort_values(["blank", "ret"], ascending=False)
    filled = update_meta(list(zip(need["isin"], need["yahoo"])), meta_budget_s)
    notes.append(f"Sector and market-cap data updated for {filled} of {len(need)} shares due for it.")
    try:
        apply_index_sectors()
    except Exception as e:  # earlier labels stay in place if the list is unavailable
        notes.append(f"NSE index industry list not updated ({type(e).__name__}).")
    fresh = read_df("SELECT isin, sector, industry, market_cap FROM instruments").set_index("isin")
    work = work.drop(columns=["sector", "industry", "market_cap"]).join(fresh, on="isin")
    work = work.astype(object).where(work.notna(), None)

    finished = datetime.now(IST).isoformat(timespec="seconds")
    rows = []
    for r in work.to_dict("records"):
        m = computed.get(r["isin"])
        if not m:
            continue
        sector = r["sector"] if isinstance(r["sector"], str) and r["sector"] else None
        r["sector"] = sector
        mcap = float(r["market_cap"]) / CR if r["market_cap"] is not None else None
        r["mcap_cr"] = mcap
        bt, bn = SECTOR_BENCHMARKS.get(sector, (None, None))
        bs = benches.get(bt) if bt else None
        rows.append({
            "snapshot_date": snapshot_date, "as_of_ist": finished, "price_date": price_day.isoformat(),
            "isin": r["isin"], "name": r["name"], "symbol": r["nse_symbol"] or r["bse_code"],
            "exchange": uni.exchange_label(r), "series": r["nse_series"] or r["bse_group"], "yahoo": r["yahoo"],
            "sector": sector or UNCLASSIFIED, "industry": r["industry"], "close": r["close"], "ret_1y": m["ret"],
            "nifty500_1y": nifty_1y, "excess_1y": m["ret"] - nifty_1y if m["ret"] is not None and nifty_1y is not None else None,
            "sector_benchmark": bn, "sector_bench_1y": ind.trailing_return(bs[bs.index <= price_date]) if bs is not None else None,
            "turnover_20d_cr": m["turnover_cr"], "vol_1y": m["vol"], "mcap_cr": mcap, "flags": "; ".join(risk_flags(r, m)),
            "bullish": int(m["signals"]["bullish"] and (m["turnover_cr"] or 0) >= 0.1),
            "bullish_score": m["signals"]["score"], "bullish_detail": json.dumps(m["signals"]["detail"]),
            "bearish": int(m["bear"]["bearish"] and (m["turnover_cr"] or 0) >= 0.1),
            "bearish_score": m["bear"]["score"], "bearish_detail": json.dumps(m["bear"]["detail"]),
            "under_cap": bool(r["close"] <= PRICE_CAP),
        })
    snap = pd.DataFrame(rows)
    if snap.empty:
        notes.append("No share could be computed.")
        return _finish(snapshot_date, started, price_day.isoformat(), "failed", notes)
    eligible = snap["under_cap"] & snap["ret_1y"].notna()
    snap["overall_rank"] = snap["ret_1y"].where(eligible).rank(ascending=False, method="min")
    shown = select_display(snap)
    table = snap.assign(under_cap=snap["under_cap"].astype(int)).astype(object)
    table = table.where(table.notna(), None)
    cols = list(table.columns)
    with connect() as c, c.transaction():
        c.execute("DELETE FROM snapshots WHERE snapshot_date = %s OR snapshot_date < %s",
                  (snapshot_date, (started.date() - timedelta(days=SNAPSHOT_KEEP_DAYS)).isoformat()))
        copy_rows(c, "snapshots", cols, table.itertuples(index=False, name=None))
        c.cursor().executemany("""INSERT INTO list_members VALUES (%s, %s, %s)
                                  ON CONFLICT (isin) DO UPDATE SET last_seen = excluded.last_seen""",
                               [(i, snapshot_date, snapshot_date) for i in shown["isin"]])
    bars.prune(started.date(), BAR_KEEP_DAYS)
    snap.to_csv(SNAPSHOT_DIR / f"{snapshot_date}.csv", index=False)
    return _finish(snapshot_date, started, price_day.isoformat(), "partial" if missing > 0.5 * len(work) or nifty is None or nse is None or bse is None else "ok", notes)


def _finish(snapshot_date: str, started: datetime, price_date: str | None, status: str, notes: list[str]) -> dict:
    rec = (snapshot_date, started.isoformat(timespec="seconds"), datetime.now(IST).isoformat(timespec="seconds"),
           price_date, status, json.dumps(notes))
    with connect() as c:
        c.execute("""INSERT INTO runs VALUES (%s, %s, %s, %s, %s, %s)
                     ON CONFLICT (snapshot_date) DO UPDATE SET started_ist = excluded.started_ist,
                     finished_ist = excluded.finished_ist, price_date = excluded.price_date,
                     status = excluded.status, notes = excluded.notes""", rec)
    return {"snapshot_date": snapshot_date, "status": status, "notes": notes}


def latest_snapshot() -> tuple[pd.DataFrame, dict | None]:
    with connect() as c:
        run = c.execute("SELECT * FROM runs ORDER BY snapshot_date DESC LIMIT 1").fetchone()
    df = read_df("""SELECT s.*, m.first_seen, m.last_seen FROM snapshots s
                    LEFT JOIN list_members m ON m.isin = s.isin
                    WHERE s.snapshot_date = (SELECT MAX(snapshot_date) FROM snapshots)""")
    return df, dict(run) if run else None
