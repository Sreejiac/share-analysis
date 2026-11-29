"""Assemble the fact sheet (dossier) that grounds an analysis of one share."""
import json
from datetime import datetime, time

import pandas as pd
import yfinance as yf

from . import indicators as ind
from . import universe as uni
from .config import IST, MARKET_BENCHMARK, SECTOR_BENCHMARKS
from .refresh import download

MARKET_CLOSE = time(15, 45)


def _num(v, digits: int = 2):
    try:
        return None if v is None or pd.isna(v) else round(float(v), digits)
    except (TypeError, ValueError):
        return None


def _pct(v):
    return None if v is None else round(v * 100, 1)


def _statement(df: pd.DataFrame, rows: list[str], periods: int) -> dict:
    if df is None or df.empty:
        return {}
    cols = list(df.columns)[:periods]
    return {r: {str(c.date()): _num(df.loc[r, c] / 1e7) for c in cols} for r in rows if r in df.index}


def fundamentals(ticker: str) -> dict:
    t = yf.Ticker(ticker)
    i = t.info or {}
    plain = {"sector": "sector", "industry": "industry", "trailingPE": "trailing_pe", "forwardPE": "forward_pe", "priceToBook": "price_to_book",
             "currentRatio": "current_ratio", "debtToEquity": "debt_to_equity_pct", "numberOfAnalystOpinions": "analyst_count",
             "recommendationKey": "analyst_consensus", "targetMeanPrice": "analyst_mean_target_rs"}
    fractions = {"returnOnEquity": "return_on_equity_pct", "returnOnAssets": "return_on_assets_pct", "profitMargins": "net_margin_pct",
                 "operatingMargins": "operating_margin_pct", "revenueGrowth": "revenue_growth_yoy_pct", "earningsGrowth": "earnings_growth_yoy_pct",
                 "heldPercentInsiders": "insider_and_promoter_holding_pct", "heldPercentInstitutions": "institutional_holding_pct"}
    snapshot = {new: i[old] for old, new in plain.items() if i.get(old) is not None}
    snapshot.update({new: round(float(i[old]) * 100, 2) for old, new in fractions.items() if i.get(old) is not None})
    if i.get("marketCap"):
        snapshot["market_cap_rs_crore"] = round(i["marketCap"] / 1e7, 1)
    return {
        "snapshot": snapshot,
        "quarterly_income_rs_crore": _statement(t.quarterly_income_stmt, ["Total Revenue", "Operating Income", "Net Income"], 5),
        "annual_income_rs_crore": _statement(t.income_stmt, ["Total Revenue", "Net Income"], 4),
        "annual_balance_rs_crore": _statement(t.balance_sheet, ["Total Debt", "Net Debt", "Stockholders Equity", "Cash And Cash Equivalents"], 4),
        "annual_cash_flow_rs_crore": _statement(t.cashflow, ["Operating Cash Flow", "Capital Expenditure", "Free Cash Flow"], 4),
    }


def build_dossier(inst: dict) -> dict:
    """Raises ValueError when no price history exists, so nothing downstream can invent one."""
    ticker = uni.yahoo_ticker(inst)
    candidates = [ticker] + ([f"{inst['bse_code']}.BO"] if inst.get("bse_code") and inst.get("nse_symbol") else [])
    frames, used = {}, None
    for cand in candidates:
        frames = download([cand], period="6y")
        if cand in frames:
            used = cand
            break
    if not used:
        raise ValueError(f"No price history is available for {inst['name']}.")
    df = frames[used]
    now = datetime.now(IST)
    if len(df) > 1 and df.index[-1].date() == now.date() and now.time() < MARKET_CLOSE:
        df = df.iloc[:-1]  # today's partial bar would make figures and the verdict change during the session
    close = df["Close"]
    gaps, fund = [], {}
    try:
        fund = fundamentals(used)
    except Exception as e:  # fundamentals are optional; absence is disclosed to the reader
        gaps.append(f"Yahoo fundamentals failed ({type(e).__name__}).")
    if not fund.get("quarterly_income_rs_crore"):
        gaps.append("Quarterly results missing from Yahoo; rely on retrieved filings, if any.")

    sector = inst.get("sector") or fund.get("snapshot", {}).get("sector")
    bench_list = {MARKET_BENCHMARK[1]: MARKET_BENCHMARK[0]}
    if sector in SECTOR_BENCHMARKS:
        bench_list[SECTOR_BENCHMARKS[sector][1]] = SECTOR_BENCHMARKS[sector][0]
    else:
        gaps.append(f"No sector benchmark mapped for sector '{sector}'.")
    data = download(list(bench_list.values()), period="6y", batch=5)
    bench_closes = {n: data[t]["Close"] for n, t in bench_list.items() if t in data}
    if MARKET_BENCHMARK[1] not in bench_closes:
        gaps.append("Nifty 500 benchmark unavailable.")
    market = bench_closes.get(MARKET_BENCHMARK[1])

    one_year = close[close.index >= close.index[-1] - pd.Timedelta(days=365)]
    perf = {w: _pct(ind.trailing_return(close, d)) for w, d in (("1m", 30), ("3m", 91), ("6m", 182), ("1y", 365), ("3y", 1095))}
    last = float(close.iloc[-1])
    weekly = close.resample("W-FRI").last().dropna()
    monthly = close.resample("ME").last().dropna()
    v = df["Volume"].fillna(0)
    a = ind.atr(df)
    probability = ind.base_rates(close)
    turnover = (close * v).tail(20).median() / 1e7
    if not pd.isna(turnover) and turnover < 0.1:
        probability = {"defensible": False, "reason": "Median daily turnover under Rs 10 lakh: historical closes may not be achievable prices."}

    return {
        "identity": {"company": inst["name"], "isin": inst["isin"], "nse_symbol": inst.get("nse_symbol"), "nse_series": inst.get("nse_series"),
                     "bse_code": inst.get("bse_code"), "bse_group": inst.get("bse_group"), "exchange": uni.exchange_label(inst),
                     "data_ticker": used, "sector": sector, "industry": inst.get("industry") or fund.get("snapshot", {}).get("industry")},
        "price": {"official_close_rs": inst.get("close"), "official_close_date": inst.get("price_date"), "official_source": "NSE/BSE bhavcopy",
                  "latest_yahoo_close_rs": _num(last), "latest_yahoo_bar_date": str(close.index[-1].date()),
                  "note": "Calculations use the latest completed daily bar. Prices are not real-time."},
        "generated_at_ist": datetime.now(IST).isoformat(timespec="seconds"),
        "performance_pct": perf,
        "benchmarks_pct": {n: {w: _pct(ind.trailing_return(c, d)) for w, d in (("1m", 30), ("3m", 91), ("1y", 365))} for n, c in bench_closes.items()},
        "benchmark_note": "Indices are price indices (no dividends); share returns are dividend and split adjusted.",
        "risk": {"annualised_vol_1y_pct": _pct(ind.annual_vol(close)), "max_drawdown_1y_pct": _pct(float((one_year / one_year.cummax() - 1).min())),
                 "current_drawdown_from_1y_high_pct": _pct(last / float(one_year.max()) - 1), "median_turnover_20d_rs_crore": _num(turnover),
                 "untraded_share_of_last_60_days_pct": _pct(float((v.tail(60) == 0).mean()))},
        "adverse_periods": {"largest_drawdowns_up_to_6y": ind.drawdown_episodes(close),
                            "stress_vs_nifty500": ind.stress_behaviour(close, market) if market is not None else {"available": False}},
        "technicals": {
            "bullish_rule": {**ind.bullish_signals(df, market), "score_out_of": 6},
            "bearish_rule": {**ind.bearish_signals(df, market), "score_out_of": 6},
            "daily": ind.timeframe_state(close, 50, 200), "weekly": ind.timeframe_state(weekly, 10, 40), "monthly": ind.timeframe_state(monthly, 6, 12),
            "atr14_rs": _num(a.iloc[-1]), "volume_20d_vs_60d_ratio": _num(v.tail(20).mean() / v.tail(60).mean()) if v.tail(60).mean() else None,
            "support_resistance": ind.support_resistance(df), "candlesticks_last_5_sessions": ind.candlestick_patterns(df),
            "high_52w_rs": _num(one_year.max()), "low_52w_rs": _num(one_year.min()),
        },
        "historical_base_rate": probability,
        "scenario_price_ranges_rs": ind.scenarios(close),
        "fundamentals": {"source": "Yahoo Finance via yfinance (unofficial; may be incomplete or lag filings)", "retrieved_at_ist": datetime.now(IST).isoformat(timespec="seconds"), **fund},
        "data_gaps": gaps,
    }


def to_json(dossier: dict) -> str:
    return json.dumps(dossier, ensure_ascii=False, default=str, sort_keys=True)
