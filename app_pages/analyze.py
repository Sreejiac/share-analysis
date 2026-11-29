from html import escape

import groq
import streamlit as st

from research import analysis, llm, rag, report, sources, universe

st.session_state.setdefault("chat", None)

st.html('<div class="page-head"><div class="eyebrow">RESEARCH CHAT</div><h1>Analyze a share</h1>'
        '<p>A one-to-three month view with sources. Investment research, not a guarantee of profit. Prices are end-of-day or delayed.</p></div>')

SUGGESTIONS = ["What could make this conclusion wrong?", "What are the biggest risks?", "Which price levels matter most?"]
COLOURS = {"Positive": "green", "Mixed": "orange", "Negative": "red", "Consider": "green", "Wait for better conditions": "orange", "Avoid for now": "red",
           "High": "green", "Medium": "orange", "Low": "red"}


def ask_model(prompt: str) -> tuple[str, str | None] | None:
    """Show a clear message for provider errors and return None so the page stays usable."""
    try:
        return llm.generate(prompt)
    except groq.AuthenticationError:
        st.error("Groq could not authenticate. Update GROQ_API_KEY in the app's Secrets (Streamlit Cloud: Manage app > Settings > Secrets) "
                 "or in the .env file when running locally, then restart the app.")
    except groq.RateLimitError:
        st.error("Groq's rate limit was reached. Wait a minute and try again.")
    except (groq.APIConnectionError, groq.APIStatusError) as e:
        too_large = getattr(e, "status_code", None) == 413
        st.error("This request exceeds Groq's per-minute limit. Wait a minute and try again." if too_large else f"Groq request failed ({type(e).__name__}). Please try again.")
    return None


from_home = "pending_query" in st.session_state
if from_home:
    st.session_state.share_query = st.session_state.pop("pending_query")

with st.form("search", border=False):
    left, right = st.columns([5, 1], vertical_alignment="bottom")
    typed = left.text_input("Share name or ticker", key="share_query", placeholder="Company name, NSE symbol, BSE code or ISIN")
    submitted = right.form_submit_button("Search", type="primary", icon=":material/arrow_forward:", icon_position="right", width="stretch")
if submitted or from_home:
    st.session_state.matches = universe.search(typed)
    st.session_state.searched = typed

matches = st.session_state.get("matches")
selected = None
if matches is not None:
    if not matches:
        st.warning(f"No NSE or BSE share matched “{st.session_state.get('searched')}”. Try the exact ticker, or run the daily refresh if the list is empty.")
    elif len(matches) == 1:
        selected = matches[0]
    else:
        st.write("That matches more than one share. Choose the correct one:")
        selected = st.selectbox("Matching shares", matches, index=None, placeholder="Select a company", label_visibility="collapsed",
                                format_func=lambda m: f"{m['name']} | {universe.exchange_label(m)} | {m['nse_symbol'] or m['bse_code']} | {m['isin']}")

if selected:
    with st.container(key="identity"):
        info, price = st.columns([3, 1], vertical_alignment="center")
        info.html(f'<div class="eyebrow" style="color:#34d399">IDENTIFIED COMPANY</div><div class="id-name">{escape(selected["name"])}</div>'
                  f'<div class="id-sub">{escape(universe.exchange_label(selected))} · {escape(str(selected["nse_symbol"] or selected["bse_code"]))} · ISIN {escape(selected["isin"])}</div>')
        price.metric(f"Close on {selected['price_date']}", f"₹{selected['close']:,.2f}")
    if st.button("Run 1–3 month analysis", type="primary", icon=":material/auto_awesome:"):
        st.session_state.chat = None
        with st.status("Building the analysis", expanded=True) as status:
            try:
                st.write("Calculating price, risk and technical data")
                dossier = analysis.build_dossier(selected)
                st.write("Refreshing filings and news sources")
                gaps = sources.ingest(selected)
                st.write("Searching the knowledge base")
                book = llm.SourceBook()
                hits = rag.search(selected["isin"], f"{sources.clean_name(selected['name'])} {llm.RETRIEVAL_QUERY}")
                retrieved = book.format(hits, llm.MAX_PROMPT_CHARS - 900)
                decision = report.verdict(dossier, gaps, sum(d["source_type"] == "filing" for d in book.docs.values()))
                st.write("Writing the commentary")
                prompt = llm.narrative_prompt(decision, selected["name"], gaps, retrieved)
                result = ask_model(prompt)
                if result is None:
                    status.update(label="Analysis stopped", state="error")
                else:
                    raw, warning = result
                    clean, removed = report.verify(raw, report.allowed_numbers(retrieved), book.labels())
                    text = report.compose(dossier, decision, llm.split_narrative(clean), list(book.docs.values()), gaps, removed)
                    st.session_state.chat = {"inst": selected, "book": book, "verdict": decision, "warning": warning,
                                             "display": [{"role": "assistant", "text": text}]}
                    status.update(label="Analysis ready", state="complete", expanded=False)
            except ValueError as e:
                status.update(label="Analysis stopped", state="error")
                st.error(str(e))

chat = st.session_state.chat
if chat:
    st.divider()
    st.subheader(chat["inst"]["name"])
    v = chat["verdict"]
    with st.container(horizontal=True):
        st.badge(v["view"], color=COLOURS[v["view"]])
        st.badge(v["action"], color=COLOURS[v["action"]])
        st.badge(f"{v['confidence']} confidence", color=COLOURS[v["confidence"]])
    if chat["warning"]:
        st.warning(chat["warning"])
    for m in chat["display"]:
        with st.chat_message(m["role"]):
            st.markdown(m["text"])

    picked = None
    with st.container(horizontal=True):
        for n, suggestion in enumerate(SUGGESTIONS):
            if st.button(suggestion, key=f"suggest_{n}"):
                picked = suggestion

    if question := (st.chat_input("Ask a follow-up about this share", submit_mode="disable") or picked):
        with st.chat_message("user"):
            st.markdown(question)
        chat["display"].append({"role": "user", "text": question})
        book = chat["book"]
        before = set(book.labels())
        hits = rag.search(chat["inst"]["isin"], question, k=8)
        context = report.followup_context(chat["display"][0]["text"])
        retrieved = book.format(hits, llm.follow_up_budget(context))
        prompt = llm.follow_up_prompt(v, context, question, retrieved)
        with st.chat_message("assistant"), st.spinner("Checking the evidence"):
            result = ask_model(prompt)
            if result is None:
                chat["display"].pop()
            else:
                raw, warning = result
                clean, removed = report.verify(raw, report.allowed_numbers(prompt), book.labels())
                added = [d for d in book.docs.values() if d["label"] not in before and f"[{d['label']}]" in clean]
                if added:
                    clean += "\n\n**New sources cited**\n\n" + report.source_lines(added)
                if removed:
                    clean += f"\n\n_{removed} statement(s) removed because a figure could not be traced to the supplied data._"
                st.markdown(clean)
                if warning:
                    st.warning(warning)
                chat["display"].append({"role": "assistant", "text": clean})
