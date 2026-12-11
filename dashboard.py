import os
import sqlite3
import pandas as pd
import streamlit as st

from doc_tailor import generate_tailored_docs
from gemini_client import build_gemini_web_handoff, tailor_documents_with_gemini

st.set_page_config(page_title="Dubai Job Radar", layout="wide")
st.title("Dubai Principal / Staff & AI Job Radar")

conn = sqlite3.connect("jobs.db")
conn.execute("""
    CREATE TABLE IF NOT EXISTS jobs (
        job_hash TEXT PRIMARY KEY,
        company TEXT,
        title TEXT,
        location TEXT,
        url TEXT,
        description TEXT,
        match_score INTEGER,
        fit_reason TEXT,
        status TEXT DEFAULT 'NEW',
        discovered_at TEXT
    )
""")

with st.sidebar:
    st.header("Controls")
    status_filter = st.selectbox("Filter Status", ["NEW", "APPLIED", "SKIPPED", "ALL"])
    api_key_input = st.text_input(
        "Gemini Free API Key (optional override)",
        type="password",
        help="Get a free key from Google AI Studio (aistudio.google.com)",
    )
    if api_key_input:
        os.environ["GEMINI_API_KEY"] = api_key_input

query = "SELECT * FROM jobs" if status_filter == "ALL" else f"SELECT * FROM jobs WHERE status = '{status_filter}'"
df = pd.read_sql_query(f"{query} ORDER BY match_score DESC, discovered_at DESC", conn)

st.metric("Matching Roles Found", len(df))

if df.empty:
    st.info("No jobs found under this filter yet. Run `python scanner.py` to fetch the latest roles.")

for _, row in df.iterrows():
    job_hash = row["job_hash"]
    desc = row.get("description") or row["fit_reason"]
    gemini_url, prompt_text = build_gemini_web_handoff(row["company"], row["title"], row["url"], desc)

    with st.container(border=True):
        col1, col2, col3 = st.columns([5, 2.5, 2])
        with col1:
            st.markdown(f"### {row['title']} — **{row['company']}**")
            st.caption(
                f"Location: {row['location']} | Discovered: {row['discovered_at']} | "
                f"Match Score: **{row['match_score']}%**"
            )
            st.write(row["fit_reason"])

        with col2:
            st.link_button("1. Open Job Posting", row["url"], use_container_width=True)
            st.link_button(
                "2. Ask Gemini Web (Personal Account)",
                gemini_url,
                use_container_width=True,
                help="Opens gemini.google.com signed into your Google account with the role context pre-filled",
            )
            if st.button("3. Generate Tailored Resume & CL", key=f"tailor_{job_hash}", use_container_width=True):
                with st.spinner("Tailoring resume & cover letter with Gemini..."):
                    try:
                        tailored = tailor_documents_with_gemini(
                            row["company"], row["title"], row["location"], desc
                        )
                        files_out = generate_tailored_docs(row["company"], row["title"], tailored)
                        st.session_state[f"tailored_{job_hash}"] = {
                            "data": tailored,
                            "files": files_out,
                        }
                    except Exception as e:
                        st.error(f"Tailoring error: {e}")

        with col3:
            if st.button("Mark Applied", key=f"app_{job_hash}", use_container_width=True):
                conn.execute("UPDATE jobs SET status = 'APPLIED' WHERE job_hash = ?", (job_hash,))
                conn.commit()
                st.rerun()
            if st.button("Skip", key=f"skip_{job_hash}", use_container_width=True):
                conn.execute("UPDATE jobs SET status = 'SKIPPED' WHERE job_hash = ?", (job_hash,))
                conn.commit()
                st.rerun()

        if f"tailored_{job_hash}" in st.session_state:
            res = st.session_state[f"tailored_{job_hash}"]
            with st.expander("Tailored Summary, Cover Letter & Generated Files", expanded=True):
                st.markdown("**Tailored Resume Summary:**")
                st.info(res["data"].get("tailored_summary", ""))
                st.markdown("**Tailored Cover Letter:**")
                st.text_area(
                    "Copy-pasteable Cover Letter",
                    res["data"].get("cover_letter_body", ""),
                    height=180,
                    key=f"cl_txt_{job_hash}",
                )
                st.json(res["files"])
