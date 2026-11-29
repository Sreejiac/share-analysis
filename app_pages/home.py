import json
from datetime import datetime
from html import escape

import streamlit as st

from research.config import IST, IT_SECTOR, PRICE_CAP, REFRESH_DEADLINE, UNCLASSIFIED
from research.refresh import latest_snapshot, select_display

EXAMPLES = [("Tata Steel Limited", "TATASTEEL", "Metals"), ("ITC Limited", "ITC", "Consumer goods"), ("NTPC Limited", "NTPC", "Power"),
            ("Oil and Natural Gas Corporation", "ONGC", "Energy"), ("Vodafone Idea Limited", "IDEA", "Telecom")]


@st.cache_data(ttl=300)
def load():
    return latest_snapshot()


def open_analysis(query: str) -> None:
    st.session_state.pending_query = query
    st.switch_page("app_pages/analyze.py")


left, right = st.columns([1.1, 1], gap="large", vertical_alignment="center")
with left:
    st.html("""<div class="hero"><span class="pill">EVIDENCE BEFORE CONVICTION</span>
      <h1>Know the risk.<br>Read the proof.<br><em>Then decide.</em></h1>
      <p>Official exchange prices, company filings, news and technical signals for any NSE or BSE share, brought together with sources you can check.</p></div>""")
with right, st.container(key="search_card"):
    st.html('<div class="eyebrow">START HERE</div><div class="card-title">Look up a share</div><div class="muted">Search by company name, ticker, BSE code or ISIN.</div>')
    with st.form("quick_search", border=False):
        box, go = st.columns([4, 1.3], vertical_alignment="bottom")
        query = box.text_input("Search a share", placeholder="Search symbol or company name", label_visibility="collapsed")
        if go.form_submit_button("Search", type="primary", icon=":material/arrow_forward:", icon_position="right", width="stretch") and query.strip():
            open_analysis(query.strip())
    st.html('<div style="display:flex;justify-content:space-between"><b style="font-size:14px">Start with an example</b><span class="muted" style="font-size:12px">Examples, not recommendations</span></div>')
    for name, symbol, sector in EXAMPLES:
        with st.container(key=f"example_{symbol}", horizontal=True, vertical_alignment="center"):
            st.html(f'<div class="ex"><div class="ex-mark">{escape(name[0])}</div><div><div class="ex-name">{escape(name)}</div>'
                    f'<span class="tag">{escape(symbol)}</span><span class="muted" style="font-size:13px">{escape(sector)}</span></div></div>', width="stretch")
            if st.button("View", key=f"view_{symbol}", type="tertiary", icon=":material/arrow_forward:", icon_position="right"):
                open_analysis(symbol)

df, run = load()
if df.empty or run is None:
    st.warning("Run the daily refresh to build the first snapshot.", title="No snapshot yet")
    st.stop()

now = datetime.now(IST)
as_of = df["as_of_ist"].iloc[0]
snapshot_date, price_date = df["snapshot_date"].iloc[0], df["price_date"].iloc[0]
frame = df.assign(under_cap=df["under_cap"].astype(bool))
ranked = int((frame["under_cap"] & frame["ret_1y"].notna()).sum())

st.space("large")
st.html('<div class="page-head"><div class="eyebrow">DAILY LIST</div><h1>Today\'s shares at or under ₹300</h1>'
        f'<p>Official exchange closes for {escape(str(price_date))}, not live quotes. Data as of {datetime.fromisoformat(as_of).strftime("%d %b %Y, %I:%M %p")} IST.</p></div>')

has_bearish = "bearish" in frame and frame["bearish"].notna().any()
bearish_now = frame[(frame["bearish"] == 1) & frame["under_cap"]] if has_bearish else frame.head(0)
a, b, e, c, d = st.columns(5)
a.metric("Ranked shares", f"{ranked:,}", border=True)
b.metric("Still bullish", f"{int(df['bullish'].sum()):,}", border=True)
e.metric("Strongly bearish", f"{len(bearish_now):,}" if has_bearish else "After next refresh", border=True)
c.metric("Nifty 500, one year", f"{df['nifty500_1y'].dropna().iloc[0]:.1%}" if df["nifty500_1y"].notna().any() else "Unavailable", border=True)
d.metric("Price date", str(price_date), border=True)

if run["status"] == "failed":
    st.error(f"Showing the older snapshot from {snapshot_date}. Details: {'; '.join(json.loads(run['notes']))}", title="Latest refresh failed")
elif snapshot_date != now.date().isoformat() and now.time() >= REFRESH_DEADLINE:
    st.warning(f"Today's refresh has not completed, so this data is from {snapshot_date}. It is not current.", title="Data is delayed")
elif run["status"] == "partial":
    st.warning("; ".join(json.loads(run["notes"])), title="Partial data today")
elif datetime.fromisoformat(as_of).time() > REFRESH_DEADLINE:
    st.info("Today's snapshot finished after the 8:30 AM IST target.")

st.info("Past performance does not predict future returns. Being on a list is not a recommendation to buy. Small and micro-cap shares can be hard to sell and can fall sharply. "
        "One-year return is a price return adjusted for splits and bonus issues, not dividends.")

with st.expander("Refresh details"):
    for note in json.loads(run["notes"]):
        st.write(note)

view = st.segmented_control("List", ["Top one-year performers", "Still showing strong bullish signals", "Showing strong bearish signals"],
                            default="Top one-year performers", label_visibility="collapsed", required=True)

config = {
    "overall_rank": st.column_config.NumberColumn("Overall rank", format="%d", help="Rank among all shares under the price cap, by one-year return."),
    "name": "Company", "symbol": "Ticker", "exchange": "Exchange", "close": st.column_config.NumberColumn("Price ₹", format="%.2f"),
    "ret_1y": st.column_config.NumberColumn("1-year return", format="percent"),
    "nifty500_1y": st.column_config.NumberColumn("Nifty 500", format="percent"),
    "excess_1y": st.column_config.NumberColumn("vs Nifty 500", format="percent"),
    "sector_benchmark": "Sector index", "sector_bench_1y": st.column_config.NumberColumn("Sector index 1Y", format="percent"),
    "turnover_20d_cr": st.column_config.NumberColumn("Turnover ₹ cr/day", format="%.2f"),
    "mcap_cr": st.column_config.NumberColumn("Market cap ₹ cr", format="%.0f"), "flags": "Risk flags", "as_of_ist": "Data timestamp",
}
base = ["overall_rank", "name", "symbol", "exchange", "close", "ret_1y", "nifty500_1y", "excess_1y", "sector_benchmark", "sector_bench_1y", "turnover_20d_cr", "mcap_cr", "flags", "as_of_ist"]

if view == "Top one-year performers":
    shown = select_display(frame)
    st.caption(f"Shares at or under ₹{PRICE_CAP:.0f}. Every sector gets the same number of rows, with fewer for IT. Within a sector, shares are ordered strictly "
               "by one-year return, and the overall rank column is unaffected by these display limits.")
    with st.expander(f"All {ranked:,} ranked shares, including those without sector data"):
        everything = frame[frame["under_cap"] & frame["ret_1y"].notna()].sort_values("overall_rank")
        st.dataframe(everything[["overall_rank", "name", "sector"] + base[2:]], column_config={**config, "sector": "Sector"}, hide_index=True, alt="All ranked shares by one-year return")
    sectors = [s for s in sorted(shown["sector"].unique()) if s != UNCLASSIFIED]
    for sector in sectors + ([UNCLASSIFIED] if UNCLASSIFIED in set(shown["sector"]) else []):
        st.subheader(sector + (" (reduced coverage)" if sector == IT_SECTOR else ""))
        if sector == UNCLASSIFIED:
            st.caption("Sector data was not available for these shares.")
        rows = shown[shown["sector"] == sector].sort_values("ret_1y", ascending=False)
        st.dataframe(rows[base], column_config=config, hide_index=True, alt=f"Top one-year performers in {sector}")


def strong(detail: str) -> str:
    return "; ".join(k for k, ok in json.loads(detail).items() if ok)


signal_config = {**config, "sector": "Sector", "score": "Signals met", "signals": st.column_config.TextColumn("Signals still strong", width="large"),
                 "first_seen": "First listed", "as_of_ist": "Last checked (IST)"}

if view == "Still showing strong bullish signals":
    st.caption("Rule: close above 50-day average above 200-day average, plus at least four of: RSI 50 to 75, MACD above signal, "
               "within 15% of 52-week high, 20-day volume at or above 60-day, 3-month return beating Nifty 500. Median daily turnover must be at least ₹10 lakh.")
    bull = df[(df["bullish"] == 1) & df["first_seen"].notna()].copy().sort_values(["bullish_score", "ret_1y"], ascending=False)
    if bull.empty:
        st.info("No share from current or earlier lists meets the bullish rule today.")
    else:
        bull["signals"] = bull["bullish_detail"].map(strong)
        bull["score"] = bull["bullish_score"].astype(str) + "/6"
        bull["flags"] = [("Now above price cap; " if not uc else "") + f for uc, f in zip(bull["under_cap"].astype(bool), bull["flags"])]
        cols = ["name", "symbol", "exchange", "sector", "close", "ret_1y", "score", "signals", "first_seen", "as_of_ist", "turnover_20d_cr", "flags"]
        st.dataframe(bull[cols], hide_index=True, alt="Shares still meeting the bullish rule",
                     column_config=signal_config)
elif view == "Showing strong bearish signals":
    st.caption("Rule: close below 50-day average below 200-day average, plus at least four of: RSI 25 to 50, MACD below signal, "
               f"within 15% of 52-week low, 20-day volume at or above 60-day, 3-month return trailing Nifty 500. Shares at or under ₹{PRICE_CAP:.0f} "
               "with median daily turnover of at least ₹10 lakh. A falling trend can reverse at any time; this list is not advice to sell or short.")
    if not has_bearish:
        st.info("The bearish list appears after the next daily refresh, which calculates it for every share.")
    elif bearish_now.empty:
        st.info("No share at or under the price cap meets the bearish rule today.")
    else:
        bear = bearish_now.sort_values(["bearish_score", "ret_1y"], ascending=[False, True]).copy()
        bear["signals"] = bear["bearish_detail"].map(strong)
        bear["score"] = bear["bearish_score"].astype(int).astype(str) + "/6"
        cols = ["name", "symbol", "exchange", "sector", "close", "ret_1y", "score", "signals", "as_of_ist", "turnover_20d_cr", "flags"]
        st.dataframe(bear[cols], hide_index=True, alt="Shares meeting the bearish rule", column_config=signal_config)
