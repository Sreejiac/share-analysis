# India share research chatbot

A local RAG chatbot for individual NSE and BSE shares: a daily list of shares at or under ₹300, plus an evidence-based 1–3 month analysis of any listed share.

## Setup

1. Copy `.env.example` to `.env` and set `GROQ_API_KEY`. `YOUTUBE_API_KEY` is optional and enables YouTube commentary.
2. Start the app:

   ```powershell
   & "$env:USERPROFILE\.venvs\share-research\Scripts\python.exe" -m streamlit run streamlit_app.py
   ```

3. Register the daily refresh once, for 07:30 IST: `powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1`. The PC must be on and signed in, or the task runs at the next opportunity and the app shows the data as delayed.

Run a refresh by hand with `python scripts\daily_refresh.py` using the same interpreter. Tests: `python -m pytest tests`.

## How it works

| Part | File | Purpose |
|---|---|---|
| Universe | `research/universe.py` | Official NSE and BSE bhavcopy files, merged by ISIN, plus ticker search |
| Daily job | `research/refresh.py` | Ranking, risk flags, dated snapshot, bullish list |
| Analytics | `research/indicators.py` | All price calculations, base rates and scenario ranges |
| Fact sheet | `research/analysis.py` | Per-share data given to Claude |
| Sources | `research/sources.py` | NSE filings, news RSS, YouTube, uploads |
| Retrieval | `research/rag.py` | Local embeddings and BM25, fused by reciprocal rank |
| Answering | `research/llm.py` | Prompt, citations and streaming through Groq |

The database and embedding model are in `%LOCALAPPDATA%\ShareResearch`, outside OneDrive so sync cannot lock them. Each day's snapshot is also saved to `snapshots/YYYY-MM-DD.csv`.

## Known limitations

- Prices are end-of-day. An 8:30 AM snapshot uses the previous trading day's close.
- The daily ranking uses official NSE/BSE daily files, adjusted for splits and bonuses using NSE's corporate-actions feed, and is a price return that excludes dividends. An action is applied only if the actual price move agrees with it. BSE-only splits are inferred from an ISIN change and flagged. Shares with an unexplained price gap are flagged and not ranked.
- Sector, market cap, per-share analysis history and fundamentals still come from Yahoo Finance through `yfinance`, an unofficial source that can throttle, lag or omit small companies.
- Official industry labels are available only for the roughly 750 Nifty Total Market members. Other sectors fill gradually from Yahoo, strongest performers first, because of its rate limits. Until then shares appear under Unclassified, and the "All ranked shares" table on the home page shows every ranked share regardless.
- BSE's announcements API refuses automated requests, so BSE-only companies have no exchange filings unless you upload them. This is reported as a data gap.
- View, Action, Confidence and all figures, tables, probabilities and scenarios are produced by code in `research/report.py`. The verdict rules are a stated judgement, not a validated predictor.
- The AI (`openai/gpt-oss-120b` on Groq's free tier) sees only retrieved filings and news when writing the commentary, not the data sheet. Sentences with a figure not found in those sources are removed automatically, but that check only confirms a number exists in them. It cannot catch a real number used in a wrong claim, so read the commentary critically.
- News items are headlines and feed summaries, not full articles.
- Profit probability is a historical base rate of the share's own past windows, never a forecast, and is withheld for short or illiquid histories.
