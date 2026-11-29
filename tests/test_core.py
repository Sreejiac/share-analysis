import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from research import indicators as ind  # noqa: E402
from research import bars, llm, rag, refresh, report, universe  # noqa: E402


def frame(close):
    idx = pd.bdate_range("2021-01-01", periods=len(close))
    s = pd.Series(close, index=idx, dtype=float)
    return pd.DataFrame({"Open": s * 0.995, "High": s * 1.01, "Low": s * 0.98, "Close": s, "Volume": 10000.0})


def test_merge_prefers_nse_and_drops_funds():
    cols = ["ISIN", "TckrSymb", "FinInstrmId", "SctySrs", "FinInstrmNm", "ClsPric"]
    nse = pd.DataFrame([["INE1", "ABC", "1", "EQ", "ABC LTD", 100.0], ["INF9", "NIFTYBEES", "2", "EQ", "ETF", 50.0]], columns=cols)
    bse = pd.DataFrame([["INE1", "ABC", "500001", "A", "ABC LTD", 101.0], ["INE2", "XYZ", "500002", "X", "XYZ LTD", 20.0]], columns=cols)
    m = universe.merge_exchanges(nse, bse).set_index("isin")
    assert set(m.index) == {"INE1", "INE2"}
    assert m.loc["INE1", "close"] == 100.0 and m.loc["INE2", "close"] == 20.0
    assert universe.exchange_label(m.loc["INE1"].to_dict()) == "NSE+BSE"
    assert universe.yahoo_ticker(m.loc["INE2"].to_dict()) == "500002.BO"


def test_merge_survives_one_exchange_missing():
    cols = ["ISIN", "TckrSymb", "FinInstrmId", "SctySrs", "FinInstrmNm", "ClsPric"]
    bse = pd.DataFrame([["INE2", "XYZ", "500002", "X", "XYZ LTD", 20.0]], columns=cols)
    assert universe.merge_exchanges(None, bse)["close"].tolist() == [20.0]


def test_action_factors_from_nse_wording():
    assert bars.action_factor("Bonus 2:1") == pytest.approx(1 / 3)
    assert bars.action_factor("Bonus 7:5") == pytest.approx(5 / 12)
    assert bars.action_factor("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share") == pytest.approx(0.1)
    assert bars.action_factor("Dividend - Rs 5 Per Share") is None
    assert bars.action_factor("Rights 3:4 @ Premium Rs 78/-") is None


def _bars(prices, isins=None):
    idx = pd.bdate_range("2025-01-01", periods=len(prices))
    p = pd.Series(prices, index=idx, dtype=float)
    return pd.DataFrame({"open": p, "high": p, "low": p, "close": p, "volume": 100.0, "isin": isins or ["INE1"] * len(p)})


def test_confirmed_action_removes_split_from_returns():
    d = _bars([100, 102, 51, 52])
    out, info = bars.adjust(d, {d.index[2]: 0.5})
    assert info == {"inferred": 0, "gap": False, "applied": 1}
    assert out["Close"].iloc[0] == pytest.approx(50) and out["Close"].iloc[-1] == 52
    assert out["Volume"].iloc[0] == pytest.approx(200)


def test_action_rejected_when_price_disagrees_and_gap_flagged():
    d = _bars([100, 102, 101, 40])
    out, info = bars.adjust(d, {d.index[2]: 0.5})
    assert info["applied"] == 0 and info["gap"] is True
    assert out["Close"].iloc[0] == 100


def test_isin_change_infers_standard_split():
    d = _bars([100, 100, 20.5, 21], ["A", "A", "B", "B"])
    out, info = bars.adjust(d, {})
    assert info["inferred"] == 1 and out["Close"].iloc[0] == pytest.approx(20)


def test_official_industries_map_to_known_sectors():
    from research.config import SECTOR_BENCHMARKS
    assert refresh.INDUSTRY_TO_SECTOR["Information Technology"] == "Technology"
    assert set(refresh.INDUSTRY_TO_SECTOR.values()) <= set(SECTOR_BENCHMARKS) | {"Communication Services"}


def test_nan_symbol_is_treated_as_missing():
    row = {"nse_symbol": float("nan"), "bse_code": "500002"}
    assert universe.yahoo_ticker(row) == "500002.BO"
    assert universe.exchange_label(row) == "BSE"


def test_trailing_return_requires_full_year():
    assert ind.trailing_return(frame(np.linspace(100, 110, 100))["Close"]) is None
    s = frame([100.0] * 300 + [150.0])["Close"]
    assert ind.trailing_return(s) == pytest.approx(0.5)


def test_bullish_rule_true_for_rising_false_for_falling():
    rng = np.random.default_rng(1)
    up = 100 * np.exp(np.cumsum(0.002 + rng.normal(0, 0.004, 400)))
    df = frame(up)
    flat = pd.Series(100.0, index=df.index)
    assert ind.bullish_signals(df, flat)["detail"]["trend: close > 50-day avg > 200-day avg"]
    assert not ind.bullish_signals(frame(up[::-1]), flat)["bullish"]
    assert not ind.bullish_signals(frame(up[:100]), flat)["bullish"]


def test_bearish_rule_mirrors_bullish():
    rng = np.random.default_rng(1)
    up = 100 * np.exp(np.cumsum(0.002 + rng.normal(0, 0.004, 400)))
    down = 100 * np.exp(np.cumsum(-0.002 + rng.normal(0, 0.004, 400)))
    flat = pd.Series(100.0, index=frame(up).index)
    bear = ind.bearish_signals(frame(down), flat)
    assert bear["detail"]["trend: close < 50-day avg < 200-day avg"] and bear["detail"]["3-month return trails Nifty 500"]
    assert not ind.bearish_signals(frame(up), flat)["bearish"]
    assert not ind.bearish_signals(frame(down[:100]), flat)["bearish"]
    assert not ind.bullish_signals(frame(down), flat)["bullish"]


def test_base_rate_withheld_on_short_history_and_bounded():
    assert ind.base_rates(frame(np.linspace(1, 2, 300))["Close"])["defensible"] is False
    rng = np.random.default_rng(2)
    r = ind.base_rates(frame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1000))))["Close"])
    h = r["horizons"]["3_month_63d"]
    assert r["defensible"] and h["non_overlapping_windows"] == (1000 - 63) // 63
    assert h["interval_90pct"][0] <= h["historical_positive_pct"] <= h["interval_90pct"][1]


def test_drawdown_depth_and_recovery():
    df = frame([100, 110, 55, 80, 120, 130] + [130] * 5)
    e = ind.drawdown_episodes(df["Close"])[0]
    assert e["depth_pct"] == -50.0 and e["recovered_on"] is not None


def test_scenarios_are_ordered():
    rng = np.random.default_rng(3)
    s = ind.scenarios(frame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 300))))["Close"])["3_month"]
    assert s["bearish"] < s["base_low"] < s["base_high"] < s["bullish"]


def test_engulfing_detected():
    idx = pd.bdate_range("2024-01-01", periods=3)
    df = pd.DataFrame({"Open": [100, 100, 94], "High": [101, 101, 104], "Low": [99, 95, 93], "Close": [100.5, 96, 103]}, index=idx, dtype=float)
    assert any("bullish engulfing" in p["patterns"] for p in ind.candlestick_patterns(df))


def test_display_limits_do_not_change_order():
    rows = [{"sector": s, "under_cap": True, "ret_1y": 1.0 - i / 100, "isin": f"{s}{i}"} for s in ("Technology", "Energy") for i in range(20)]
    d = refresh.select_display(pd.DataFrame(rows))
    assert (d["sector"] == "Technology").sum() == 6 and (d["sector"] == "Energy").sum() == 10
    assert d[d["sector"] == "Energy"]["ret_1y"].is_monotonic_decreasing


def test_chunking_overlaps_and_terminates():
    chunks = rag.chunk_text("Sentence number one is here. " * 200)
    assert len(chunks) > 3 and all(len(c) <= 1000 for c in chunks)


def test_source_book_stable_and_escapes():
    book = llm.SourceBook()
    hit = dict(doc_id=7, source_type="news", publisher="X", published_at=None, title="<T>", content_note="", text="a & b")
    assert book.label(hit) == book.label(hit) == "S1"
    assert "&lt;T&gt;" in book.format([hit])


def test_source_budget_keeps_best_hits_and_labels_only_those():
    book = llm.SourceBook()
    hits = [dict(doc_id=i, source_type="news", publisher="X", published_at=None, title="T", content_note="", text="x" * 900) for i in range(5)]
    out = book.format(hits, budget=2400)
    assert len(book.docs) == 2 and 'id="S2"' in out and 'id="S3"' not in out
    assert "None retrieved" in llm.SourceBook().format(hits, budget=10)


def test_generate_request_and_length_warning():
    calls = {}

    def create(**kw):
        calls.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="ab"))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    text, warning = llm.generate("x", client)
    assert text == "ab" and "limit" in warning
    assert calls["messages"][0]["role"] == "system" and calls["temperature"] == 0


def dossier(score=3, share=-12.0, turnover=1.8, roe=13.0, growth=-21.0, fcf=77.0, series="EQ"):
    return {
        "identity": {"company": "ABC Ltd", "nse_symbol": "ABC", "bse_code": "500001", "nse_series": series, "bse_group": "B", "exchange": "NSE+BSE"},
        "price": {"official_close_rs": 183.22, "official_close_date": "2026-11-06", "latest_yahoo_close_rs": 183.22, "latest_yahoo_bar_date": "2026-11-06"},
        "generated_at_ist": "2026-11-09T15:00:00", "performance_pct": {"1m": -4.0, "3m": 1.0, "1y": share},
        "benchmarks_pct": {"Nifty 500": {"1m": 7.0, "3m": -1.0, "1y": -0.1}}, "benchmark_note": "Note.",
        "risk": {"annualised_vol_1y_pct": 46.8, "max_drawdown_1y_pct": -39.7, "current_drawdown_from_1y_high_pct": -16.0, "median_turnover_20d_rs_crore": turnover, "untraded_share_of_last_60_days_pct": 0.0},
        "adverse_periods": {"largest_drawdowns_up_to_6y": [{"peak_date": "a", "trough_date": "b", "depth_pct": -60.5, "recovered_on": None}], "stress_vs_nifty500": {"available": False}},
        "technicals": {"bullish_rule": {"score": score, "detail": {"x": True}}, "daily": None, "weekly": None, "monthly": None, "atr14_rs": 10.0, "volume_20d_vs_60d_ratio": 1.05,
                       "support_resistance": {"support": [{"level": 159.03, "touches": 4}], "resistance": [{"level": 202.16, "touches": 3}]}, "candlesticks_last_5_sessions": [], "high_52w_rs": 224.8, "low_52w_rs": 132.3},
        "historical_base_rate": {"defensible": False, "reason": "Too short."}, "scenario_price_ranges_rs": {"available": False, "reason": "x"},
        "fundamentals": {"source": "Y", "retrieved_at_ist": "t", "snapshot": {"net_margin_pct": 6.7, "return_on_equity_pct": roe, "earnings_growth_yoy_pct": growth},
                         "annual_cash_flow_rs_crore": {"Free Cash Flow": {"2025-03-31": -5.0, "2026-03-31": fcf}}, "quarterly_income_rs_crore": {"Net Income": {"2026-09-30": 9.0}}},
        "data_gaps": [],
    }


def test_verdict_is_deterministic_and_mapped():
    a = report.verdict(dossier(), {}, 3)
    assert a == report.verdict(dossier(), {}, 3)
    assert a["view"] == "Mixed" and a["action"] == "Wait for better conditions"
    assert report.verdict(dossier(score=6, share=40, growth=30), {}, 3)["view"] == "Positive"
    assert report.verdict(dossier(score=1, share=-40, roe=2, fcf=-4), {}, 3)["action"] == "Avoid for now"


def test_thin_liquidity_overrides_positive():
    v = report.verdict(dossier(score=6, share=40, growth=30, turnover=0.05), {}, 3)
    assert v["view"] == "Positive" and v["action"] == "Avoid for now" and v["overrides"]


def test_confidence_falls_with_missing_evidence():
    assert report.verdict(dossier(), {}, 3)["confidence"] == "Medium"
    assert report.verdict(dossier(turnover=0.5), {"a": "x", "b": "y"}, 0)["confidence"] == "Low"


def test_verify_drops_untraceable_figures_and_keeps_good_ones():
    allowed = report.allowed_numbers("margin 6.68 cash 73.58 debt 1,234.5")
    text = "- Margin was 6.7% [D]. Revenue rose 35% [D].\n- Cash ₹73.58 crore in FY26 over 3 months [S1].\n- Invented 999 [S9]."
    out, removed = report.verify(text, allowed, {"S1"})
    assert "6.7%" in out and "35%" not in out and "73.58" in out and "999" not in out and removed == 2


def test_verify_normalises_full_width_citations():
    out, removed = report.verify("Strong margins 【D】 and more 【S2】.", set(), {"S2"})
    assert "[D]" in out and "[S2]" in out and removed == 0


def test_split_narrative_marks_missing_parts():
    n = llm.split_narrative("@@OUTLOOK\nfine\n@@FOR\n- a\n@@END")
    assert n["OUTLOOK"] == "fine" and n["FOR"] == "- a" and n["CHANGE"] == llm.MISSING


def test_report_has_all_sections_in_order_with_verdict_from_code():
    d = dossier()
    v = report.verdict(d, {}, 3)
    text = report.compose(d, v, dict.fromkeys(llm.SECTIONS, "note"), [], {"news": "no key"}, 2)
    assert [int(x) for x in re.findall(r"^### (\d+)\.", text, re.M)] == list(range(1, 12))
    assert "**Mixed. Wait for better conditions.**" in text and "no key" in text and "2 AI-written" in text
    assert "No figure is given" in text


def test_negative_equity_blocks_positive():
    d = dossier(score=6, share=40, growth=30)
    d["fundamentals"]["annual_balance_rs_crore"] = {"Stockholders Equity": {"2026-03-31": -9000.0}}
    assert report.verdict(d, {}, 3)["view"] != "Positive"


def test_narrative_prompt_excludes_the_data_sheet():
    v = report.verdict(dossier(), {}, 3)
    prompt = llm.narrative_prompt(v, "ABC Ltd", {}, "<retrieved_sources>x</retrieved_sources>")
    assert "dossier" not in prompt.lower() and "ABC Ltd" in prompt


def test_evidence_sections_use_code_written_points():
    d = dossier()
    v = report.verdict(d, {}, 3)
    text = report.compose(d, v, dict.fromkeys(llm.SECTIONS, "note"), [], {}, 0)
    section_six = text.split("### 6.")[1].split("### 7.")[0]
    assert "Free cash flow" in section_six and "Earnings growth" in text.split("### 7.")[1]
    assert "### 9." in text and "### 2." in report.followup_context(text) and "### 6." not in report.followup_context(text)


def test_database_row_reads_by_name_and_position():
    from research.db import Row
    r = Row(["isin", "close"], ["INE1", 12.5])
    assert r["isin"] == r[0] == "INE1" and r[1] == 12.5 and dict(r) == {"isin": "INE1", "close": 12.5}
    same_name = Row(["?column?", "?column?"], [305, 1108])
    assert same_name[0] == 305 and same_name[1] == 1108


def test_keyword_query_and_vector_literal_are_safe_for_postgres():
    assert rag.keyword_query("Q2 results: profit & debt!") == "Q2 | results | profit | debt"
    assert rag.keyword_query("a ! &") == ""
    assert rag.vector_literal([0.5, -1]) == "[0.500000,-1.000000]"
    assert "\x00" not in "".join(rag.chunk_text("bad\x00byte text"))


def test_dedupe_key_is_stable_and_separates_shares():
    a = rag.dedupe_key("INE1", "news", "https://x/1")
    assert a == rag.dedupe_key("INE1", "news", "https://x/1") != rag.dedupe_key("INE2", "news", "https://x/1")
