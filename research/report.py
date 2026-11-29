"""Fixed-rule verdict and the code-written parts of the report. No figure here passes through the LLM."""
import re

RESTRICTED = {"BE", "BZ", "SM", "ST", "T", "XT", "M", "MT", "MS", "Z"}


def _f(v, suffix: str = "", digits: int = 2) -> str:
    return "n/a" if v is None else f"{v:,.{digits}f}{suffix}"


def _latest(row: dict | None) -> tuple[str | None, float | None]:
    if not row:
        return None, None
    for key in sorted(row, reverse=True):
        if row[key] is not None:
            return key, row[key]
    return None, None


def verdict(d: dict, gaps: dict[str, str], filing_sources: int) -> dict:
    """Same inputs, same result. The weights are a stated judgement, not a validated model."""
    snap = d["fundamentals"].get("snapshot", {})
    risk, tech = d["risk"], d["technicals"]["bullish_rule"]
    points: list[tuple[int, str]] = []
    score = tech.get("score", 0)
    points.append(({6: 2, 5: 2, 4: 1, 3: 0, 2: -1}.get(score, -2), f"Technical rule met {score} of 6 tests"))
    share, market = d["performance_pct"].get("1y"), d["benchmarks_pct"].get("Nifty 500", {}).get("1y")
    if share is not None and market is not None:
        gap = share - market
        points.append((1 if gap > 10 else -1 if gap < -10 else 0, f"One-year return {share:+.1f}% against Nifty 500 {market:+.1f}%"))
    margin, roe = snap.get("net_margin_pct"), snap.get("return_on_equity_pct")
    if margin is not None:
        points.append((-1 if margin < 0 else 1 if roe is not None and roe >= 12 else 0, f"Net margin {margin:.1f}%, return on equity {_f(roe, '%', 1)}"))
    growth = snap.get("earnings_growth_yoy_pct")
    if growth is not None:
        points.append((-1 if growth < -20 else 1 if growth > 20 else 0, f"Earnings growth {growth:+.1f}% year on year"))
    leverage = snap.get("debt_to_equity_pct")
    if leverage is not None and leverage > 100:
        points.append((-1, f"Debt to equity {leverage:.0f}%"))
    fcf_date, fcf = _latest(d["fundamentals"].get("annual_cash_flow_rs_crore", {}).get("Free Cash Flow"))
    if fcf is not None:
        points.append((1 if fcf > 0 else -1, f"Free cash flow ₹{fcf:,.1f} crore in the year to {fcf_date}"))
    equity_date, equity = _latest(d["fundamentals"].get("annual_balance_rs_crore", {}).get("Stockholders Equity"))
    if equity is not None and equity < 0:
        points.append((-3, f"Negative shareholders' equity of ₹{equity:,.1f} crore at {equity_date}"))
    ident = d["identity"]
    if ident.get("nse_series") in RESTRICTED or ident.get("bse_group") in RESTRICTED and not ident.get("nse_symbol"):
        points.append((-1, "Trades in a restricted, SME or Z segment"))

    total = sum(p for p, _ in points)
    view = "Positive" if total >= 2 else "Negative" if total <= -2 else "Mixed"
    overrides = []
    if view == "Positive" and equity is not None and equity < 0:
        view = "Mixed"
        overrides.append("A company with negative shareholders' equity cannot score Positive")
    action = {"Positive": "Consider", "Mixed": "Wait for better conditions", "Negative": "Avoid for now"}[view]
    turnover, untraded, vol = risk.get("median_turnover_20d_rs_crore"), risk.get("untraded_share_of_last_60_days_pct") or 0, risk.get("annualised_vol_1y_pct") or 0
    if turnover is None or turnover < 0.1 or untraded >= 20:
        action = "Avoid for now"
        overrides.append("Liquidity is too thin to rely on being able to sell")
    elif view == "Positive" and vol > 80:
        action = "Wait for better conditions"
        overrides.append(f"Annualised volatility of {vol:.1f}% is too high to act on a positive score")

    weak = []
    if not d["fundamentals"].get("quarterly_income_rs_crore"):
        weak.append("quarterly results are missing")
    if not filing_sources:
        weak.append("no exchange filings were available")
    if not d["historical_base_rate"].get("defensible"):
        weak.append("price history is too short or too thin for a base rate")
    if turnover is None or turnover < 1:
        weak.append("trading is thin")
    if gaps or d["data_gaps"]:
        weak.append("some data sources were unavailable")
    confidence = "High" if not weak else "Medium" if len(weak) <= 2 else "Low"
    return {"view": view, "action": action, "confidence": confidence, "score": total, "points": points, "overrides": overrides, "weak": weak}


def _scenarios(d: dict) -> str:
    s = d["scenario_price_ranges_rs"]
    if not s.get("available"):
        return f"Not available: {s.get('reason')}"
    levels = d["technicals"]["support_resistance"]
    sup = levels["support"][0]["level"] if levels["support"] else None
    res = levels["resistance"][0]["level"] if levels["resistance"] else None
    m1, m3 = s["1_month"], s["3_month"]
    return (f"| | 1 month | 3 months | Supported by | Weakened by |\n|---|---|---|---|---|\n"
            f"| **Bullish** | ₹{m1['bullish']:,.2f} | ₹{m3['bullish']:,.2f} | Sustained close above resistance ₹{_f(res)} | Rejection at that level |\n"
            f"| **Base** | ₹{m1['base_low']:,.2f} to ₹{m1['base_high']:,.2f} | ₹{m3['base_low']:,.2f} to ₹{m3['base_high']:,.2f} | Trading between ₹{_f(sup)} and ₹{_f(res)} | A close outside that band |\n"
            f"| **Bearish** | ₹{m1['bearish']:,.2f} | ₹{m3['bearish']:,.2f} | Sustained close below support ₹{_f(sup)} | Support holding |\n\n"
            f"Method: volatility-scaled ranges from {s['annual_vol_pct']:.1f}% annualised volatility, assuming no drift. These are estimates, not promised outcomes. [D]")


def _probability(d: dict) -> str:
    b = d["historical_base_rate"]
    if not b.get("defensible"):
        return f"No figure is given. {b.get('reason', 'The evidence is insufficient for a defensible estimate.')}"
    rows = "\n".join(
        f"- **{label}:** rose in {h['historical_positive_pct']}% of past windows (90% interval {h['interval_90pct'][0]}% to {h['interval_90pct'][1]}%, "
        f"{h['non_overlapping_windows']} independent windows). Median {h['return_median_pct']:+}%, 10th to 90th percentile {h['return_p10_pct']:+}% to {h['return_p90_pct']:+}%."
        for label, h in (("One month", b["horizons"]["1_month_21d"]), ("Three months", b["horizons"]["3_month_63d"])))
    return f"{rows}\n\nThis is how often the share rose historically, not a forecast. Sample: {b['sample']}. {b['limitations']} [D]"


def _performance(d: dict) -> str:
    p, b = d["performance_pct"], d["benchmarks_pct"]
    names = list(b)
    head = "| Period | This share | " + " | ".join(names) + " |\n|---|---|" + "---|" * len(names)
    rows = [f"| {label} | {_f(p.get(k), '%', 1)} | " + " | ".join(_f(b[n].get(k), "%", 1) for n in names) + " |" for label, k in (("1 month", "1m"), ("3 months", "3m"), ("1 year", "1y"))]
    return f"{head}\n" + "\n".join(rows) + f"\n\n{d['benchmark_note']} Past performance does not predict future returns. [D]"


def _fundamentals(d: dict) -> str:
    f, s = d["fundamentals"], d["fundamentals"].get("snapshot", {})
    if not s:
        return "Fundamental data was not available. [D]"
    lines = [f"- Valuation: P/E {_f(s.get('trailing_pe'), '', 1)}, price to book {_f(s.get('price_to_book'), '', 2)}, market cap ₹{_f(s.get('market_cap_rs_crore'), ' crore', 1)}",
             f"- Profitability: net margin {_f(s.get('net_margin_pct'), '%', 1)}, operating margin {_f(s.get('operating_margin_pct'), '%', 1)}, return on equity {_f(s.get('return_on_equity_pct'), '%', 1)}",
             f"- Growth, year on year: revenue {_f(s.get('revenue_growth_yoy_pct'), '%', 1)}, earnings {_f(s.get('earnings_growth_yoy_pct'), '%', 1)}",
             f"- Holdings: promoters and insiders {_f(s.get('insider_and_promoter_holding_pct'), '%', 1)}, institutions {_f(s.get('institutional_holding_pct'), '%', 1)}"]
    for group, label, keys in (("annual_income_rs_crore", "Annual income", ("Total Revenue", "Net Income")), ("annual_balance_rs_crore", "Balance sheet", ("Total Debt", "Net Debt", "Cash And Cash Equivalents")),
                               ("annual_cash_flow_rs_crore", "Annual cash flow", ("Operating Cash Flow", "Free Cash Flow")), ("quarterly_income_rs_crore", "Latest quarter", ("Total Revenue", "Net Income"))):
        parts = []
        for k in keys:
            date, value = _latest(f.get(group, {}).get(k))
            if value is not None:
                parts.append(f"{k} ₹{value:,.1f} crore ({date})")
        if parts:
            lines.append(f"- {label}: " + ", ".join(parts))
    lines.append(f"\nSource: {f['source']}, retrieved {f['retrieved_at_ist']}. [D]")
    return "\n".join(lines)


def _adverse(d: dict) -> str:
    a, r = d["adverse_periods"], d["risk"]
    lines = [f"- Annualised volatility {_f(r['annualised_vol_1y_pct'], '%', 1)}. Maximum one-year drawdown {_f(r['max_drawdown_1y_pct'], '%', 1)}. Now {_f(r['current_drawdown_from_1y_high_pct'], '%', 1)} from the one-year high."]
    for e in a["largest_drawdowns_up_to_6y"]:
        end = f"recovered on {e['recovered_on']}" if e["recovered_on"] else "not yet recovered"
        lines.append(f"- Fall of {e['depth_pct']}% from {e['peak_date']} to {e['trough_date']}, {end}.")
    s = a["stress_vs_nifty500"]
    if s.get("available"):
        lines.append(f"- Against Nifty 500: beta {_f(s['beta_up_to_3y'])}, downside capture {_f(s['downside_capture_monthly'])} times.")
        lines += [f"- In {m['month']}, Nifty 500 moved {m['benchmark_pct']}% and this share {m['share_pct']}%." for m in s["worst_benchmark_months"][:3]]
    return "\n".join(lines) + "\n\nPast falls show what has happened, not the limit of what could. [D]"


def _technicals(d: dict) -> str:
    t = d["technicals"]
    last = d["price"]["latest_yahoo_close_rs"]
    lines = []
    for label, key, short, long in (("Daily", "daily", 50, 200), ("Weekly", "weekly", 10, 40), ("Monthly", "monthly", 6, 12)):
        s = t.get(key)
        if s:
            lines.append(f"- {label}: close {'above' if s['close_above_short_avg'] else 'below'} the {short}-bar average of ₹{s[f'sma{short}']:,.2f}; "
                         f"that average is {'above' if s['short_avg_above_long_avg'] else 'below'} the {long}-bar average of ₹{s[f'sma{long}']:,.2f}. "
                         f"RSI {s['rsi14']}. MACD {'above' if s['macd_above_signal'] else 'below'} signal.")
    levels = t["support_resistance"]
    lines.append(f"- Last adjusted close ₹{_f(last)}. 52-week range ₹{_f(t['low_52w_rs'])} to ₹{_f(t['high_52w_rs'])}. ATR ₹{_f(t['atr14_rs'])}. 20-day volume is {_f(t['volume_20d_vs_60d_ratio'])} times the 60-day average.")
    lines.append("- Support: " + (", ".join(f"₹{x['level']:,.2f}" for x in levels["support"]) or "none identified") + ". Resistance: " + (", ".join(f"₹{x['level']:,.2f}" for x in levels["resistance"]) or "none identified") + ".")
    candles = t["candlesticks_last_5_sessions"]
    lines.append("- Candlesticks: " + ("; ".join(f"{c['date']}: {', '.join(c['patterns'])}" for c in candles) if candles else "none detected in the last 5 sessions") + ". These are mechanical labels and weak evidence alone.")
    for label, key in (("Bullish", "bullish_rule"), ("Bearish", "bearish_rule")):
        rule = t.get(key)
        if rule is None:
            continue
        lines.append(f"- {label} rule: {rule.get('score', 0)} of 6.")
        lines += [f"  - {'Met' if ok else 'Not met'}: {name}" for name, ok in rule.get("detail", {}).items()]
    return "\n".join(lines) + " [D]"


def source_lines(docs: list[dict]) -> str:
    out = []
    for s in docs:
        title = (s["title"] or "Untitled").replace("[", "(").replace("]", ")")
        link = f"[{title}]({s['url']})" if str(s["url"]).startswith("http") else title
        out.append(f"- **{s['label']}** {s['source_type']}, {s['publisher']}, published {s['published_at'] or 'date unknown'}: {link}. {s['content_note']}")
    return "\n".join(out)


def compose(d: dict, v: dict, n: dict[str, str], docs: list[dict], gaps: dict[str, str], removed: int) -> str:
    i, p = d["identity"], d["price"]
    tickers = " / ".join(x for x in (i.get("nse_symbol"), i.get("bse_code")) if x)
    reasons = "\n".join(f"- {'+' if pts > 0 else ''}{pts}: {text}" for pts, text in v["points"])
    support = "\n".join(f"- {text}. [D]" for pts, text in v["points"] if pts > 0) or "- No scored factor was positive."
    r = d["risk"]
    risk_lines = [f"Annualised volatility {_f(r['annualised_vol_1y_pct'], '%', 1)} and a maximum one-year drawdown of {_f(r['max_drawdown_1y_pct'], '%', 1)}"]
    if r["median_turnover_20d_rs_crore"] is None or r["median_turnover_20d_rs_crore"] < 5:
        risk_lines.append(f"Median daily turnover of only ₹{_f(r['median_turnover_20d_rs_crore'])} crore over 20 days, which can make a position hard to sell")
    against = "\n".join(f"- {text}. [D]" for text in [t for pts, t in v["points"] if pts < 0] + v["overrides"] + risk_lines)
    override = "".join(f"\n\n**Override:** {x}." for x in v["overrides"])
    why = ", ".join(v["weak"]) if v["weak"] else "no major data gaps were found"
    all_gaps = list(gaps.values()) + d["data_gaps"]
    if removed:
        all_gaps.append(f"{removed} AI-written statement(s) were removed because a figure could not be traced to the supplied data.")
    gap_text = "\n".join(f"- {g}" for g in all_gaps) or "- None reported."
    return f"""### 1. Company, ticker, exchange, share price, and data timestamp
**{i['company']}**, {tickers}, {i['exchange']}. Official close **₹{_f(p['official_close_rs'])}** on {p['official_close_date']} (exchange file). Latest completed daily bar {p['latest_yahoo_bar_date']}. Generated {d['generated_at_ist']} IST. Not a live quote. [D]

### 2. Conclusion
**{v['view']}. {v['action']}.** Fixed-rule score {v['score']:+d} (+2 or more is Positive, -2 or less is Negative). The rule weights are a stated judgement, not a validated predictor.

{reasons}{override}

### 3. One-to-three-month outlook and confidence
{n['OUTLOOK']}

**Confidence in this analysis: {v['confidence']}** ({why}). This is separate from the chance of profit.

### 4. Approximate profit probability
{_probability(d)}

### 5. Bullish, base, and bearish scenarios
{_scenarios(d)}

### 6. Evidence for the investment case
**From the data**

{support}

**From filings and news**

{n['FOR']}

### 7. Evidence against it and key risks
**From the data**

{against}

**From filings and news**

{n['AGAINST']}

**What could make this wrong, and what would change it**

{n['CHANGE']}

### 8. One-year performance and benchmark comparison
{_performance(d)}

### 9. Fundamental and adverse-period analysis
{_fundamentals(d)}

**Adverse periods**

{_adverse(d)}

### 10. Technical and candlestick analysis
{_technicals(d)}

### 11. Sources, publication dates, and any data gaps
{source_lines(docs) or '- No retrieved documents.'}

**[D]** is the fact sheet built from official exchange files and Yahoo Finance data.

**Data gaps**

{gap_text}"""


def followup_context(report_text: str) -> str:
    """The code-written, clearly labelled sections: far harder to misread than raw JSON."""
    wanted = re.findall(r"### (?:2|4|5|8|9|10)\..*?(?=### \d+\.|\Z)", report_text, re.S)
    return "\n".join(wanted)


CITE = re.compile(r"\[(?:D|S\d+)\]")
IGNORED = re.compile(r"\b(?:FY\s?\d+|Q[1-4]|H[12])\b|\b\d{4}-\d{2}-\d{2}\b|\b\d+[- ](?:day|bar|week|month|year)s?\b|\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", re.I)
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def allowed_numbers(text: str) -> set[float]:
    return {float(t.replace(",", "")) for t in NUMBER.findall(text)}


def _traceable(token: str, allowed: set[float]) -> bool:
    value = float(token.replace(",", ""))
    digits = len(token.split(".")[1]) if "." in token else 0
    if digits == 0 and (value <= 12 or 1990 <= value <= 2100):
        return True
    return value in allowed or any(round(a, digits) == value for a in allowed)


def verify(text: str, allowed: set[float], known_labels: set[str]) -> tuple[str, int]:
    """Drop any sentence holding a figure absent from the supplied data, and any invented citation."""
    text = re.sub(r"【\s*(D|S\d+)[^】]*】", r"[\1]", text)
    text = re.sub(r"\[(S\d+)\]", lambda m: m[0] if m[1] in known_labels else "", text)
    kept_lines, removed = [], 0
    for line in text.splitlines():
        lead = re.match(r"\s*(?:[-*•]\s+)?", line)[0]
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z₹\[*])", line[len(lead):])
        good = []
        for s in sentences:
            scrubbed = IGNORED.sub(" ", CITE.sub(" ", s))
            if all(_traceable(t, allowed) for t in NUMBER.findall(scrubbed)):
                good.append(s)
            else:
                removed += 1
        if good and " ".join(good).strip():
            kept_lines.append(lead + " ".join(good))
        elif not line.strip():
            kept_lines.append("")
    return "\n".join(kept_lines).strip(), removed
