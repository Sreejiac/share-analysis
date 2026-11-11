import streamlit as st

st.set_page_config(page_title="Share Research India", page_icon=":material/monitoring:", layout="wide")

home = st.Page("app_pages/home.py", title="Home", default=True)
analyze = st.Page("app_pages/analyze.py", title="Analyze")
library = st.Page("app_pages/library.py", title="Knowledge base")
page = st.navigation([home, analyze, library], position="hidden")

st.html("""
<style>
  header[data-testid="stHeader"] { display: none; }
  [data-testid="stMainBlockContainer"] { padding-top: 0; max-width: 1280px; }
  html, body, [data-testid="stAppViewContainer"], [data-testid="stMain"] { overflow-x: clip; }

  .st-key-topbar { background: #0b1220; box-shadow: 0 0 0 100vmax #0b1220; clip-path: inset(0 -100vmax); padding: 14px 0; margin-bottom: 28px; }
  .st-key-topbar a p, .st-key-topbar a span { color: #e6edf3 !important; font-weight: 600; }
  .st-key-topbar a:hover { background: rgba(16,185,129,.16); }
  .brand { display: flex; align-items: center; gap: 12px; white-space: nowrap; }
  .brand-mark { width: 44px; height: 44px; flex: none; border-radius: 12px; display: grid; place-items: center; color: #fff;
                font-size: 22px; font-weight: 800; background: linear-gradient(135deg, #34d399, #059669); }
  .brand-name { color: #fff; font-size: 19px; font-weight: 800; line-height: 1.15; }
  .brand-name b { color: #34d399; font-weight: 800; }
  .brand-sub { color: #94a3b8; font-size: 12px; }

  .pill { display: inline-block; padding: 7px 16px; border-radius: 999px; border: 1px solid #a7e3cc; background: #ecfdf5;
          color: #047857; font-size: 12px; font-weight: 800; letter-spacing: .12em; }
  .hero h1 { font-size: clamp(44px, 6vw, 76px); line-height: 1.02; font-weight: 900; letter-spacing: -.035em; color: #0f1b2d; margin: 22px 0 18px; padding: 0; }
  .hero h1 em { font-style: normal; color: #10b981; }
  .hero p { font-size: 18px; line-height: 1.6; color: #475569; max-width: 540px; }
  .page-head h1 { font-size: 40px; font-weight: 900; letter-spacing: -.03em; color: #0f1b2d; margin: 12px 0 4px; padding: 0; }
  .page-head p { color: #64748b; font-size: 16px; margin: 0 0 14px; }
  .eyebrow { color: #047857; font-size: 12px; font-weight: 800; letter-spacing: .14em; }
  .card-title { font-size: 26px; font-weight: 800; color: #0f1b2d; margin: 2px 0 0; letter-spacing: -.02em; }
  .muted { color: #64748b; font-size: 14px; }

  .st-key-search_card { background: linear-gradient(180deg, #f1f8f5 0, #fff 150px); border: 1px solid #dbe7e1; border-radius: 22px;
                        padding: 24px; box-shadow: 0 18px 48px -28px rgba(15,27,45,.35); }
  [class*="st-key-example_"] { border: 1px solid #e3ece8; border-radius: 14px; padding: 8px 14px; transition: border-color .15s, box-shadow .15s; }
  [class*="st-key-example_"]:hover { border-color: #34d399; box-shadow: 0 6px 18px -12px rgba(5,150,105,.6); }
  .ex { display: flex; gap: 14px; align-items: center; }
  .ex-mark { width: 40px; height: 40px; flex: none; border-radius: 10px; background: #0f1b2d; color: #fff; display: grid; place-items: center; font-weight: 800; }
  .ex-name { font-weight: 700; color: #0f1b2d; font-size: 15px; }
  .tag { display: inline-block; background: #ecfdf5; border: 1px solid #a7e3cc; color: #047857; font-size: 11px; font-weight: 800; border-radius: 5px; padding: 1px 7px; margin-right: 8px; }
  [class*="st-key-example_"] button p { color: #059669; font-weight: 700; }
  .st-key-identity { background: #0b1220; border-radius: 18px; padding: 22px 26px; }
  .st-key-identity p, .st-key-identity [data-testid="stMetricValue"], .st-key-identity [data-testid="stMetricLabel"] * { color: #e6edf3 !important; }
  .id-name { color: #fff; font-size: 26px; font-weight: 800; letter-spacing: -.02em; }
  .id-sub { color: #94a3b8; font-size: 13px; }
  @media (max-width: 640px) {
    .brand-sub { display: none; }
    .brand-name { font-size: 16px; }
    .brand-mark { width: 36px; height: 36px; font-size: 18px; }
    .st-key-topbar { flex-wrap: wrap; row-gap: 4px; }
    .st-key-search_card { padding: 16px; }
    .page-head h1 { font-size: 30px; }
    .hero p { font-size: 16px; }
    .ex-name { font-size: 14px; }
  }
</style>
""")

with st.container(key="topbar", horizontal=True, vertical_alignment="center", gap="medium"):
    st.html("""<div class="brand"><div class="brand-mark">₹</div>
      <div><div class="brand-name">Share<b>Research</b></div><div class="brand-sub">NSE and BSE evidence, in one place</div></div></div>""", width="stretch")
    st.page_link(home, label="Home")
    st.page_link(analyze, label="Analyze")
    st.page_link(library, label="Knowledge base")

page.run()
