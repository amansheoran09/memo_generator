"""Step 7.2: the Investment Memo Generator app.

    streamlit run app.py

Shows the cached memos in results/. It never calls an AI model. The sliders
re-run the valuation and the verdict locally, from the data/ cache, which is
not in git; without that cache the memo, workings and downloads still work.
"""
import json

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from src import app_support as support

st.set_page_config(page_title="Investment Memo Generator", layout="wide")
settings = support.load_settings()
tickers = support.companies()
if not tickers:
    st.error("No memos in results/. Run narrate, then python -m src.summary.")
    st.stop()


@st.cache_data
def cached_result(ticker):
    result = support.load_result(ticker)
    result["pdf_bytes"] = result["pdf"].read_bytes() if result["pdf"] else None
    result["pdf"] = None
    return result


@st.cache_data(show_spinner="Re-running the valuation and verdict...")
def cached_rerun(ticker, rate, terminal, cap):
    return support.rerun(ticker, rate, terminal, cap)


def pct(value, places=1):
    return "n/m" if value is None else f"{value:.{places}%}"


def rupees(value):
    return "n/m" if value is None else f"₹{value:,.2f}"


# ---- sidebar: company and sliders -------------------------------------------
with st.sidebar:
    st.title("Memo Generator")
    ticker = st.selectbox("Company", tickers)
    result = cached_result(ticker)
    facts_doc = result["facts"]
    defaults = support.slider_defaults(facts_doc)
    st.subheader("Valuation assumptions")
    ranges = settings["sliders"]
    live = support.has_local_data(ticker)
    values = {}
    for key, label in (("discount_rate", "Discount rate (cost of equity)"),
                       ("terminal_growth", "Terminal growth"),
                       ("growth_cap", "Growth cap (any projected year)")):
        r = ranges[key]
        start = min(max(defaults[key], r["min"]), r["max"])
        values[key] = st.slider(label, float(r["min"]), float(r["max"]),
                                float(round(start / r["step"]) * r["step"]),
                                float(r["step"]), format="%.4f",
                                key=f"{ticker}-{key}", disabled=not live)
    if not live:
        st.caption("Re-running needs the local data cache (data/ is not in "
                   "git). The memo below is the cached result.")
    st.caption("No AI model is called by this app. "
               + facts_doc.get("units_note", ""))

# ---- header: the memo's locked figures against the slider re-run -------------
locked = facts_doc.get("locked", {})
st.header(f"{locked.get('company_name', ticker)} ({ticker})")
memo_cols = st.columns(4)
memo_cols[0].metric("Verdict in the memo", locked.get("verdict", "n/m"))
memo_cols[1].metric("Overall score", locked.get("display", {}).get("overall_score", "n/m"))
memo_cols[2].metric("Base-case fair value (DCF)",
                    locked.get("display", {}).get("fair_value_base", "n/m"))
memo_cols[3].metric("Price", locked.get("display", {}).get("price", "n/m"))
st.caption(f"Upside: {locked.get('upside_label', 'n/m')}")

if live:
    changed = any(abs(values[k] - defaults[k]) > 1e-9 for k in values)
    if changed:
        try:
            again = cached_rerun(ticker, values["discount_rate"],
                                 values["terminal_growth"], values["growth_cap"])
        except Exception as error:      # shown, never hidden
            st.error(f"Could not re-run: {error}")
        else:
            st.subheader("With your assumptions")
            cols = st.columns(4)
            cols[0].metric("Verdict", again["verdict"],
                           None if again["verdict"] == locked.get("verdict")
                           else f"was {locked.get('verdict')}", delta_color="off")
            cols[1].metric("Overall score", f"{again['overall']:.2f}/10",
                           f"{again['overall'] - locked.get('overall_score', 0):+.2f}")
            cols[2].metric("Base-case fair value (DCF)",
                           rupees(again["fair_value_base"]))
            cols[3].metric("Upside", pct(again["upside"], 0))
            st.caption(f"DCF range {rupees(again['fair_value_bear'])} to "
                       f"{rupees(again['fair_value_bull'])}; discount rate "
                       f"{pct(again['discount_rate'])}, terminal growth "
                       f"{pct(again['terminal_growth'])}. Upside basis: "
                       f"{again['upside_source'] or 'DCF base case'}.")
            st.info(again["verdict_reason"])
            st.caption("The memo text is not rewritten: it describes the "
                       "configured assumptions.")

# ---- tabs --------------------------------------------------------------------
memo_tab, workings_tab, flags_tab, logs_tab, feedback_tab = st.tabs(
    ["Memo", "Workings", "Red flags", "Logs", "Feedback"])

with memo_tab:
    left, right = st.columns(2)
    if result["pdf_bytes"]:
        left.download_button("Download PDF", result["pdf_bytes"],
                             file_name=f"{ticker}_memo.pdf",
                             mime="application/pdf")
    right.download_button("Download facts JSON",
                          json.dumps(facts_doc, ensure_ascii=False, indent=2),
                          file_name=f"{ticker}_facts.json",
                          mime="application/json")
    if result["memo_html"]:
        components.html(result["memo_html"], height=1400, scrolling=True)
    else:
        st.markdown(result["memo_md"])

with workings_tab:
    st.write("Every number in the memo is one of these facts. The memo cites "
             "them by id; the footnotes give the source and formula.")
    query = st.text_input("Filter by id or label", "")
    rows = pd.DataFrame(support.facts_rows(facts_doc))
    if query:
        mask = (rows["id"].str.contains(query, case=False)
                | rows["label"].str.contains(query, case=False, na=False))
        rows = rows[mask]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    with st.expander("Text facts (company notes, caveats, verdict reason)"):
        st.json(facts_doc.get("text", {}))

with flags_tab:
    flags = pd.DataFrame(support.flag_rows(facts_doc))
    fired = flags[flags["result"] == "triggered"] if not flags.empty else flags
    st.write(f"{len(fired)} of {len(flags)} red-flag tests fired.")
    st.dataframe(flags, hide_index=True, use_container_width=True)

with logs_tab:
    st.write("What the number and citation checkers found in each section. "
             "The target is zero unverified numbers.")
    st.dataframe(pd.DataFrame(support.check_rows(result["checks"])),
                 hide_index=True, use_container_width=True)
    entries = result["log"]
    if entries:
        st.write(f"Narrative log: {len(entries)} entries (prompts, answers "
                 "and checker results, every run).")
        pick = st.selectbox("Entry", range(len(entries)), index=len(entries) - 1,
                            format_func=lambda i: (
                                f"{entries[i].get('time', '')} "
                                f"{entries[i].get('section', '')} attempt "
                                f"{entries[i].get('attempt', '')}"))
        st.json(entries[pick], expanded=False)

with feedback_tab:
    st.write("Rate a section from 1 to 5 and, if you like, edit it. Both "
             "versions are saved.")
    sections = support.memo_sections(result["memo_md"])
    section = st.selectbox("Section", list(sections), key=f"section-{ticker}")
    with st.form(f"feedback-{ticker}-{section}"):
        rating = st.slider("Rating", 1, 5, 3)
        edited = st.text_area("Text (edit if you want)", sections[section],
                              height=220, key=f"text-{ticker}-{section}")
        if st.form_submit_button("Save"):
            support.save_feedback(ticker, section, rating, sections[section],
                                  edited)
            st.success("Saved.")
    history = support.load_feedback(ticker)
    if history:
        trend = support.rating_trend(history)
        st.write("Average rating per day")
        st.line_chart(pd.Series(trend, name="average rating"))
        st.dataframe(pd.DataFrame(history)[["time", "section", "rating"]],
                     hide_index=True)

st.divider()
st.caption("Educational project. Not investment advice. The author is not a "
           "SEBI-registered research analyst.")
