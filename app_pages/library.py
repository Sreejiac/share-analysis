import pandas as pd
import streamlit as st

from research import rag, sources, universe

st.html('<div class="page-head"><div class="eyebrow">YOUR SOURCES</div><h1>Knowledge base</h1>'
        '<p>Filings, news and YouTube sources are fetched per share when you run an analysis. Add your own documents here.</p></div>')

summary = rag.corpus_summary()
if summary:
    st.dataframe(pd.DataFrame(summary), hide_index=True, alt="Documents held, by source type",
                 column_config={"source_type": "Source", "documents": "Documents", "last_retrieved": "Last retrieved (IST)"})

st.subheader("Add a document")
company = st.text_input("Share ticker or name", placeholder="Leave blank for a document that applies to every share")
matches = universe.search(company) if company.strip() else []
target = None
if company.strip():
    if matches:
        target = st.selectbox("Matching share", matches, format_func=lambda m: f"{m['name']} | {m['nse_symbol'] or m['bse_code']}")
    else:
        st.warning("No matching share found.")

with st.form("upload", clear_on_submit=True):
    file = st.file_uploader("PDF, text or Markdown file", type=["pdf", "txt", "md"])
    title = st.text_input("Title")
    published = st.date_input("Publication date", value=None)
    if st.form_submit_button("Add to knowledge base"):
        if file is None:
            st.error("Choose a file first.")
        elif company.strip() and target is None:
            st.error("Select a matching share or clear the share field.")
        else:
            with st.spinner("Indexing"):
                ok, message = sources.add_upload(target["isin"] if target else None, file.name, file.getvalue(), title, published.isoformat() if published else None)
            (st.success if ok else st.warning)(message)
