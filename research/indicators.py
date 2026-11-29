"""Deterministic price analytics. Every number the LLM cites about price comes from here."""
import math

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, min_periods=n).mean()
    return 100 - 100 / (1 + gain / loss.replace(0, np.nan))


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series]:
    line = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    return line, line.ewm(span=9, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, min_periods=n).mean()


def trailing_return(close: pd.Series, days: int = 365) -> float | None:
    """Adjusted return over a calendar window; None if the share has not traded that long."""
    close = close.dropna()
    if close.empty:
        return None
    target = close.index[-1] - pd.Timedelta(days=days)
    if close.index[0] > target + pd.Timedelta(days=7):
        return None
    base = close[close.index <= target]
    base_px = base.iloc[-1] if len(base) else close.iloc[0]
    return float(close.iloc[-1] / base_px - 1) if base_px > 0 else None


def annual_vol(close: pd.Series, bars: int = TRADING_DAYS) -> float | None:
    r = close.dropna().pct_change().dropna().tail(bars)
    return float(r.std() * math.sqrt(TRADING_DAYS)) if len(r) >= 60 else None


def _signal_inputs(df: pd.DataFrame, bench: pd.Series | None) -> dict | None:
    """Shared inputs for the bullish and bearish rules; None when history is too short."""
    c, v = df["Close"].dropna(), df["Volume"].fillna(0)
    if len(c) < 210:
        return None
    line, sig = macd(c)
    rel = None
    if bench is not None:
        b = bench.reindex(c.index).ffill().dropna()
        if len(b) > 64:
            rel = (c.iloc[-1] / c.iloc[-64]) - (b.iloc[-1] / b.iloc[-64])
    year = c.tail(TRADING_DAYS)
    return {"last": c.iloc[-1], "sma50": c.rolling(50).mean().iloc[-1], "sma200": c.rolling(200).mean().iloc[-1],
            "rsi": rsi(c).iloc[-1], "macd": line.iloc[-1], "signal": sig.iloc[-1], "high": year.max(), "low": year.min(),
            "vol_up": v.tail(20).mean() >= v.tail(60).mean(), "rel": rel}


def _apply_rule(tests: dict[str, bool], label: str) -> dict:
    """The trend test must pass, plus at least 4 of the other 5."""
    trend_ok = next(ok for k, ok in tests.items() if k.startswith("trend"))
    others = sum(ok for k, ok in tests.items() if not k.startswith("trend"))
    return {label: trend_ok and others >= 4, "score": int(trend_ok) + others, "detail": tests}


def bullish_signals(df: pd.DataFrame, bench: pd.Series | None) -> dict:
    """The defined bullish rule: the trend test must pass, plus at least 4 of the other 5."""
    x = _signal_inputs(df, bench)
    if x is None:
        return {"bullish": False, "score": 0, "detail": {}, "reason": "under 210 trading days of history"}
    return _apply_rule({
        "trend: close > 50-day avg > 200-day avg": bool(x["last"] > x["sma50"] > x["sma200"]),
        "momentum: RSI(14) between 50 and 75": bool(50 <= x["rsi"] <= 75),
        "MACD line above signal": bool(x["macd"] > x["signal"]),
        "within 15% of 52-week high": bool(x["last"] >= 0.85 * x["high"]),
        "20-day avg volume at or above 60-day avg": bool(x["vol_up"]),
        "3-month return beats Nifty 500": bool(x["rel"] is not None and x["rel"] > 0),
    }, "bullish")


def bearish_signals(df: pd.DataFrame, bench: pd.Series | None) -> dict:
    """The mirror of the bullish rule: the downtrend test must pass, plus at least 4 of the other 5."""
    x = _signal_inputs(df, bench)
    if x is None:
        return {"bearish": False, "score": 0, "detail": {}, "reason": "under 210 trading days of history"}
    return _apply_rule({
        "trend: close < 50-day avg < 200-day avg": bool(x["last"] < x["sma50"] < x["sma200"]),
        "momentum: RSI(14) between 25 and 50": bool(25 <= x["rsi"] <= 50),
        "MACD line below signal": bool(x["macd"] < x["signal"]),
        "within 15% of 52-week low": bool(x["last"] <= 1.15 * x["low"]),
        "20-day avg volume at or above 60-day avg": bool(x["vol_up"]),
        "3-month return trails Nifty 500": bool(x["rel"] is not None and x["rel"] < 0),
    }, "bearish")


def drawdown_episodes(close: pd.Series, top: int = 3, min_depth: float = 0.10) -> list[dict]:
    """Largest peak-to-trough falls, with days to fall and days to regain the old peak."""
    c = close.dropna()
    if len(c) < 2:
        return []
    peak = c.cummax()
    dd = c / peak - 1
    episodes, start = [], None
    for ts, is_under in (dd < 0).items():
        if is_under and start is None:
            start = ts
        elif not is_under and start is not None:
            episodes.append((start, ts))
            start = None
    if start is not None:
        episodes.append((start, None))
    out = []
    for s, end in episodes:
        window = dd.loc[s:end] if end is not None else dd.loc[s:]
        trough, depth = window.idxmin(), float(window.min())
        if depth > -min_depth:
            continue
        peak_date = c.loc[:s].index[-2] if len(c.loc[:s]) > 1 else s
        out.append({
            "peak_date": str(peak_date.date()), "trough_date": str(trough.date()),
            "depth_pct": round(depth * 100, 1), "trading_days_to_trough": int(c.loc[peak_date:trough].shape[0] - 1),
            "recovered_on": str(end.date()) if end is not None else None,
            "trading_days_trough_to_recovery": int(c.loc[trough:end].shape[0] - 1) if end is not None else None,
        })
    return sorted(out, key=lambda e: e["depth_pct"])[:top]


def stress_behaviour(close: pd.Series, bench: pd.Series, worst: int = 5) -> dict:
    """How the share moved in the benchmark's worst months, plus beta and downside capture."""
    joined = pd.concat([close, bench], axis=1, keys=["s", "b"]).ffill().dropna()
    if len(joined) < 126:
        return {"available": False}
    daily = joined.pct_change().dropna().tail(TRADING_DAYS * 3)
    var = daily["b"].var()
    monthly = joined.resample("ME").last().pct_change().dropna()
    down = monthly[monthly["b"] < 0]
    months = monthly.nsmallest(worst, "b")
    return {
        "available": True,
        "beta_up_to_3y": round(float(daily["s"].cov(daily["b"]) / var), 2) if var else None,
        "downside_capture_monthly": round(float(down["s"].mean() / down["b"].mean()), 2) if len(down) >= 6 else None,
        "worst_benchmark_months": [
            {"month": str(i.date())[:7], "benchmark_pct": round(r.b * 100, 1), "share_pct": round(r.s * 100, 1)}
            for i, r in zip(months.index, months.itertuples())
        ],
    }


def candlestick_patterns(df: pd.DataFrame, lookback: int = 5) -> list[dict]:
    d = df.dropna(subset=["Open", "High", "Low", "Close"])
    found = []
    for i in range(max(2, len(d) - lookback), len(d)):
        o, h, l, c = d[["Open", "High", "Low", "Close"]].iloc[i]
        po, _, _, pc = d[["Open", "High", "Low", "Close"]].iloc[i - 1]
        ppo, _, _, ppc = d[["Open", "High", "Low", "Close"]].iloc[i - 2]
        rng, body = h - l, abs(c - o)
        if rng <= 0:
            continue
        up, low = h - max(o, c), min(o, c) - l
        names = []
        if body / rng < 0.1:
            names.append("doji")
        elif low >= 2 * body and up <= body * 0.5:
            names.append("hammer-shaped candle")
        elif up >= 2 * body and low <= body * 0.5:
            names.append("shooting-star-shaped candle")
        if body / rng > 0.9:
            names.append("bullish marubozu" if c > o else "bearish marubozu")
        if pc < po and c > o and c >= po and o <= pc:
            names.append("bullish engulfing")
        if pc > po and c < o and o >= pc and c <= po:
            names.append("bearish engulfing")
        small_mid = abs(pc - po) < 0.4 * abs(ppc - ppo)
        if ppc < ppo and small_mid and c > o and c > (ppo + ppc) / 2:
            names.append("morning star")
        if ppc > ppo and small_mid and c < o and c < (ppo + ppc) / 2:
            names.append("evening star")
        if names:
            found.append({"date": str(d.index[i].date()), "patterns": names})
    return found


def support_resistance(df: pd.DataFrame, bars: int = TRADING_DAYS, width: int = 5, levels: int = 3) -> dict:
    d = df.tail(bars).dropna(subset=["High", "Low", "Close"])
    if len(d) < 30:
        return {"support": [], "resistance": []}
    last = float(d["Close"].iloc[-1])
    win = 2 * width + 1
    highs = d["High"][d["High"] == d["High"].rolling(win, center=True).max()].tolist()
    lows = d["Low"][d["Low"] == d["Low"].rolling(win, center=True).min()].tolist()
    tol = max(float(atr(d).iloc[-1] or 0), last * 0.01)

    def cluster(values: list[float]) -> list[dict]:
        groups: list[list[float]] = []
        for v in sorted(values):
            if groups and v - groups[-1][-1] <= tol:
                groups[-1].append(v)
            else:
                groups.append([v])
        return [{"level": round(float(np.mean(g)), 2), "touches": len(g)} for g in groups]

    points = cluster(highs + lows)
    below = sorted((p for p in points if p["level"] < last), key=lambda p: -p["level"])[:levels]
    above = sorted((p for p in points if p["level"] > last), key=lambda p: p["level"])[:levels]
    return {"support": below, "resistance": above}


def timeframe_state(close: pd.Series, short: int, long: int) -> dict | None:
    c = close.dropna()
    if len(c) < long + 2:
        return None
    s, l = c.rolling(short).mean().iloc[-1], c.rolling(long).mean().iloc[-1]
    line, sig = macd(c)
    return {
        "bars": len(c), f"sma{short}": round(float(s), 2), f"sma{long}": round(float(l), 2),
        "close_above_short_avg": bool(c.iloc[-1] > s), "short_avg_above_long_avg": bool(s > l),
        "rsi14": round(float(rsi(c).iloc[-1]), 1), "macd_above_signal": bool(line.iloc[-1] > sig.iloc[-1]),
    }


def base_rates(close: pd.Series, horizons: dict[str, int] | None = None, min_years: int = 3) -> dict:
    """Historical frequency of a gain over rolling windows of the share's own history.

    Windows overlap, so the Wilson interval uses the count of non-overlapping windows. It is a base
    rate from the past, gross of costs and not conditioned on today's setup; never a forecast.
    """
    horizons = horizons or {"1_month_21d": 21, "3_month_63d": 63}
    c = close.dropna()
    out: dict = {
        "method": "Share of all rolling windows in the sample with a positive adjusted price return.",
        "sample": f"{c.index[0].date()} to {c.index[-1].date()} ({len(c)} trading days)" if len(c) else "none",
        "limitations": "Past frequency only; overlapping windows; gross of costs, slippage and taxes; "
                       "survivorship applies; not conditioned on current signals; regimes change.",
        "horizons": {},
    }
    if len(c) < min_years * TRADING_DAYS:
        out["defensible"] = False
        out["reason"] = f"Under {min_years} years of price history."
        return out
    out["defensible"] = True
    for name, h in horizons.items():
        fwd = (c.shift(-h) / c - 1).dropna()
        p, n = float((fwd > 0).mean()), len(fwd) // h
        z = 1.645
        denom = 1 + z**2 / n
        mid = (p + z**2 / (2 * n)) / denom
        half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
        out["horizons"][name] = {
            "historical_positive_pct": round(p * 100, 1),
            "interval_90pct": [round((mid - half) * 100, 1), round((mid + half) * 100, 1)],
            "non_overlapping_windows": n,
            "return_p10_pct": round(float(fwd.quantile(0.10)) * 100, 1),
            "return_median_pct": round(float(fwd.median()) * 100, 1),
            "return_p90_pct": round(float(fwd.quantile(0.90)) * 100, 1),
        }
    return out


def scenarios(close: pd.Series) -> dict:
    """Volatility-scaled ranges (no drift assumed). Estimates, not promised outcomes."""
    c = close.dropna()
    vol = annual_vol(c)
    if vol is None:
        return {"available": False, "reason": "Under 60 trading days of history."}
    last = float(c.iloc[-1])
    out: dict = {"available": True, "method": "Last close x exp(z x annualised 1-year vol x sqrt(t)); zero drift; "
                 "bearish z=-1.28, base z from -0.5 to +0.5, bullish z=+1.28.", "annual_vol_pct": round(vol * 100, 1)}
    for name, days in (("1_month", 21), ("3_month", 63)):
        s = vol * math.sqrt(days / TRADING_DAYS)
        px = lambda z: round(last * math.exp(z * s), 2)
        out[name] = {"bearish": px(-1.28), "base_low": px(-0.5), "base_high": px(0.5), "bullish": px(1.28)}
    return out
