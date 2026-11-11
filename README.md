# India share research chatbot

A RAG chatbot for individual NSE and BSE shares: a daily list of shares at or under ₹300, plus an evidence-based 1–3 month analysis of any listed share.

## How it is hosted

| Part | Where it runs |
|---|---|
| Data: prices, daily list, filings and the search index | Supabase (Postgres with pgvector and full-text search) |
| The app | Streamlit, on your PC or on Streamlit Community Cloud |
| The daily refresh | GitHub Actions (`.github/workflows/daily-refresh.yml`), or `scripts/daily_refresh.py` on a PC |
| The written commentary | Groq (`openai/gpt-oss-120b`) |

## Setup

1. Create a Supabase project. Copy its **Session pooler** connection string (Connect > Direct > Session pooler > URI).
2. Copy `.env.example` to `.env` and set `GROQ_API_KEY` and `SUPABASE_DB_URL`. `YOUTUBE_API_KEY` is optional.
3. Install and run, with Python 3.13:

   ```powershell
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python scripts\backfill_bars.py      # first time only: about 14 months of exchange files
   .venv\Scripts\python scripts\daily_refresh.py
   .venv\Scripts\python -m streamlit run streamlit_app.py
   ```

The tables are created automatically on first connection. Tests: `python -m pytest tests`.

## Putting it online

1. In the GitHub repository, add a secret named `SUPABASE_DB_URL` (Settings > Secrets and variables > Actions). The refresh then runs daily at about 07:15 India time, and can be started by hand from the Actions tab.
2. On Streamlit Community Cloud, create an app from this repository with main file `streamlit_app.py` and Python 3.13. Under Advanced settings > Secrets, add:

   ```toml
   GROQ_API_KEY = "..."
   SUPABASE_DB_URL = "..."
   ```

Anyone with the app's link can use it and your Groq quota, so restrict viewers in the app's sharing settings if needed.

## How it works

| Part | File | Purpose |
|---|---|---|
| Storage | `research/db.py` | Supabase connection pool, table definitions, bulk reads and writes |
| Universe | `research/universe.py` | Official NSE and BSE bhavcopy files, merged by ISIN, plus ticker search |
| Price history | `research/bars.py` | Daily bars and split and bonus adjustment |
| Daily job | `research/refresh.py` | Ranking, risk flags, dated snapshot, bullish list |
| Analytics | `research/indicators.py` | All price calculations, base rates and scenario ranges |
| Fact sheet | `research/analysis.py` | Per-share data for the report |
| Sources | `research/sources.py` | NSE filings, news RSS, YouTube, uploads |
| Retrieval | `research/rag.py` | pgvector similarity and Postgres full-text search, fused by reciprocal rank |
| Report | `research/report.py` | Fixed-rule verdict and every figure in the report |
| Answering | `research/llm.py` | Prompt and commentary through Groq |

## Known limitations

- Prices are end-of-day. An 8:30 AM snapshot uses the previous trading day's close.
- The daily ranking uses official NSE/BSE daily files, adjusted for splits and bonuses using NSE's corporate-actions feed, and is a price return that excludes dividends. An action is applied only if the actual price move agrees with it. BSE-only splits are inferred from an ISIN change and flagged. Shares with an unexplained price gap are flagged and not ranked.
- Supabase's free tier holds 500 MB. Price history older than about 14 months and daily snapshots older than 45 days are deleted to stay within it. Each day's snapshot is also written to `snapshots/` where the refresh runs.
- NSE and Yahoo Finance sometimes refuse requests from cloud servers. When that happens the refresh or analysis reports it as a data gap; running the refresh from a PC avoids it.
- Sector, market cap, per-share analysis history and fundamentals come from Yahoo Finance through `yfinance`, an unofficial source that can throttle, lag or omit small companies.
- Official industry labels are available only for the roughly 750 Nifty Total Market members. Other sectors fill gradually from Yahoo. Until then shares appear under Unclassified, and the "All ranked shares" table on the home page shows every ranked share regardless.
- BSE's announcements API refuses automated requests, so BSE-only companies have no exchange filings unless you upload them. This is reported as a data gap.
- View, Action, Confidence and all figures, tables, probabilities and scenarios are produced by code in `research/report.py`. The verdict rules are a stated judgement, not a validated predictor.
- The AI sees only retrieved filings and news when writing the commentary, not the data sheet. Sentences with a figure not found in those sources are removed automatically, but that check only confirms a number exists in them. It cannot catch a real number used in a wrong claim, so read the commentary critically.
- News items are headlines and feed summaries, not full articles.
- Profit probability is a historical base rate of the share's own past windows, never a forecast, and is withheld for short or illiquid histories.
