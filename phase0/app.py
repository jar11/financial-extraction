"""Phase 1 MVP: Streamlit UI wrapping the Phase 0 extraction pipeline.

Screens (per the blueprint's §12 UI spec, the subset that matters most given
Phase 0's findings): Upload -> Progress -> Review & Approve -> Results.
Review & Approve exists specifically because Phase 0 found the model
sometimes self-contradicts (flags a value "disclosed" then omits it) and OCR
can misread a specific digit consistently — this screen is where a human
catches both cheaply, instead of either failure mode reaching the analyst's
downstream credit memo unnoticed.

Run with: streamlit run phase0/app.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import uuid

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

# `streamlit run phase0/app.py` executes this file as a top-level script
# (not as part of the `phase0` package), so relative imports fail with
# "attempted relative import with no known parent package". Put the repo
# root on sys.path and import phase0 absolutely instead.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from phase0.email_sender import EmailNotConfigured, send_workbook_email
from phase0.extract import extract_document
from phase0.fields import ASSET_ROWS, INCOME_STATEMENT_ROWS, LIABILITY_EQUITY_ROWS
from phase0.fill_template import fill_workbook
from phase0.identity_check import compute_identity, compute_income_statement
from phase0.llm_client import DEFAULT_MODEL
from phase0.merge import merge_documents

load_dotenv()

st.set_page_config(page_title="Spreads Extraction — Phase 1", layout="wide")

# The Spreads template is a fixed artifact shared across every borrower — it
# doesn't get uploaded per run, just bundled with the app.
DEFAULT_TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "template", "Financial_spreads_final.xlsx"
)

_SECTIONS: list[tuple[str, dict]] = [
    ("Non-Current Assets", {n: lbl for r, (n, lbl) in ASSET_ROWS.items() if r < 19}),
    ("Current Assets", {n: lbl for r, (n, lbl) in ASSET_ROWS.items() if r >= 19}),
    ("Equity", {n: lbl for r, (n, lbl) in LIABILITY_EQUITY_ROWS.items() if r < 19}),
    ("Non-Current Liabilities", {n: lbl for r, (n, lbl) in LIABILITY_EQUITY_ROWS.items() if 19 <= r < 27}),
    ("Current Liabilities", {n: lbl for r, (n, lbl) in LIABILITY_EQUITY_ROWS.items() if r >= 27}),
    ("Income Statement", {n: lbl for r, (n, lbl, _) in INCOME_STATEMENT_ROWS.items()}),
]


def _init_state() -> None:
    defaults = {
        "job_id": str(uuid.uuid4())[:8],
        "job_dir": None,
        "doc_results": None,  # list[(filename, DocumentExtraction)]
        "merged_years": None,  # list[MergedYear]
        "company_name": "",
        "auditor_name": "",
        "edited_values": {},  # {fye_date: {field_name: value}}
        "template_path": DEFAULT_TEMPLATE_PATH,
        "generated_workbook_path": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def _reset_job() -> None:
    if st.session_state.get("job_dir") and os.path.isdir(st.session_state["job_dir"]):
        shutil.rmtree(st.session_state["job_dir"], ignore_errors=True)
    for k in (
        "job_id", "job_dir", "doc_results", "merged_years", "company_name",
        "auditor_name", "edited_values", "generated_workbook_path",
    ):
        st.session_state.pop(k, None)
    _init_state()


def _job_dir() -> str:
    if st.session_state["job_dir"] is None:
        d = os.path.join(tempfile.gettempdir(), "phase0_jobs", st.session_state["job_id"])
        os.makedirs(d, exist_ok=True)
        st.session_state["job_dir"] = d
    return st.session_state["job_dir"]


def _run_extraction(pdf_files, model: str) -> None:
    job_dir = _job_dir()
    raw_dir = os.path.join(job_dir, "raw")
    pdf_dir = os.path.join(job_dir, "pdfs")
    os.makedirs(pdf_dir, exist_ok=True)

    doc_results = []
    with st.status("Running extraction...", expanded=True) as status:
        for uploaded in pdf_files:
            pdf_path = os.path.join(pdf_dir, uploaded.name)
            with open(pdf_path, "wb") as f:
                f.write(uploaded.getbuffer())

            st.write(f"Reading **{uploaded.name}** ...")
            try:
                doc = extract_document(pdf_path, model=model, raw_output_dir=raw_dir)
            except Exception as e:
                status.update(label=f"Failed on {uploaded.name}", state="error")
                st.error(f"Extraction failed for {uploaded.name}: {e}")
                return
            st.write(
                f"-> {doc.company_name} | auditor: {doc.auditor_name_and_grade or '(none / in-house)'} "
                f"| years found: {[y.fye_date for y in doc.years]}"
            )
            doc_results.append((uploaded.name, doc))
        status.update(label="Extraction complete", state="complete")

    merged_years, warnings = merge_documents(doc_results)
    st.info(
        f"{len(merged_years)} distinct FYE year(s) found: "
        f"{[y.fye_date for y in merged_years]}. All are shown below for review; which ones "
        f"land in the workbook (up to 3 audited + 1 interim) is decided when you generate it."
    )
    for w in warnings:
        st.info(w)

    st.session_state["doc_results"] = doc_results
    st.session_state["merged_years"] = merged_years
    st.session_state["company_name"] = doc_results[0][1].company_name
    st.session_state["auditor_name"] = next(
        (d.auditor_name_and_grade for _, d in doc_results if d.auditor_name_and_grade), ""
    ) or ""
    st.session_state["edited_values"] = {
        y.fye_date: dict(y.values) for y in merged_years
    }


def _flag_notes_by_field(year) -> dict[str, str]:
    notes: dict[str, str] = {}
    for fl in year.flags:
        if fl.field:
            prefix = f"[{fl.type}] "
            notes[fl.field] = prefix + fl.note if fl.note else prefix.strip()
    return notes


def _render_review_tab(year) -> None:
    edited = st.session_state["edited_values"][year.fye_date]
    flag_notes = _flag_notes_by_field(year)

    conflicts = year.cross_check_conflicts
    if conflicts:
        with st.expander(f"⚠️ {len(conflicts)} cross-document conflict(s) for this year", expanded=True):
            for c in conflicts:
                st.write(
                    f"**{c.field}**: chosen value {c.chosen_value:,.0f} (from {c.chosen_source}) "
                    f"vs {c.other_value:,.0f} (from {c.other_source}) — diff {c.diff:,.0f}"
                )

    if year.restatements:
        with st.expander(f"ℹ️ {len(year.restatements)} value(s) auto-preferred from a more recent report", expanded=False):
            for r in year.restatements:
                st.write(
                    f"**{r.field}**: {r.old_value:,.0f} ({r.old_source}) -> "
                    f"**{r.new_value:,.0f}** ({r.new_source}, more recent report)"
                )

    rows = []
    for section, field_map in _SECTIONS:
        for field_name, label in field_map.items():
            rows.append(
                {
                    "Section": section,
                    "Field": label,
                    "Value": edited.get(field_name),
                    "Source Page": year.provenance.get(field_name),
                    "Note": flag_notes.get(field_name, ""),
                    "_field_name": field_name,
                }
            )
    df = pd.DataFrame(rows)

    edited_df = st.data_editor(
        df,
        key=f"editor_{year.fye_date}",
        column_config={
            "Section": st.column_config.TextColumn(disabled=True),
            "Field": st.column_config.TextColumn(disabled=True),
            "Value": st.column_config.NumberColumn(help="Edit to override the extracted value"),
            "Source Page": st.column_config.NumberColumn(disabled=True),
            "Note": st.column_config.TextColumn(disabled=True),
            "_field_name": None,
        },
        hide_index=True,
        use_container_width=True,
        height=520,
    )

    # st.data_editor represents an empty numeric cell as pandas NaN, not None
    # — normalize back to None so it round-trips correctly through
    # identity_check and fill_template (which treat None as "not disclosed").
    live_values = {
        field_name: (None if pd.isna(value) else value)
        for field_name, value in zip(edited_df["_field_name"], edited_df["Value"])
    }
    st.session_state["edited_values"][year.fye_date] = live_values

    result = compute_identity(live_values, year.reported_subtotals, year.fye_date)
    col1, col2, col3 = st.columns(3)
    col1.metric("Total Assets", f"{result.total_assets:,.0f}")
    col2.metric("Total Liab + Equity", f"{result.total_liabilities + result.total_equity:,.0f}")
    col3.metric("Difference", f"{result.assets_vs_liab_equity_diff:,.0f}")
    if result.balances:
        st.success("Balances ✓")
    else:
        st.error(f"Does not balance — off by {result.assets_vs_liab_equity_diff:,.0f}")
    if result.vs_reported_subtotal_diffs:
        for key, diff in result.vs_reported_subtotal_diffs.items():
            st.warning(f"{key}: current values differ from the source document's own printed subtotal by {diff:,.0f}")

    is_result = compute_income_statement(live_values, year.reported_subtotals, year.fye_date)
    col4, col5, col6 = st.columns(3)
    col4.metric("Gross Profit", f"{is_result.gross_profit:,.0f}")
    col5.metric("Net Profit (after exceptional)", f"{is_result.net_profit_after_exceptional:,.0f}")
    col6.metric("EBITDA", f"{is_result.ebitda:,.0f}")
    if is_result.vs_reported_diffs:
        for key, diff in is_result.vs_reported_diffs.items():
            st.warning(f"{key}: computed P&L differs from the source document's own printed figure by {diff:,.0f}")


def main() -> None:
    _init_state()

    st.title("Borrower Financial Spreads — Extraction & Review")
    st.caption(
        f"Job {st.session_state['job_id']} · model: {DEFAULT_MODEL} "
        "(see phase0/llm_client.py to change)"
    )

    with st.sidebar:
        st.header("New borrower")
        if st.button("Start over / new borrower"):
            _reset_job()
            st.rerun()

    st.header("1. Upload")
    pdf_files = st.file_uploader(
        "Borrower financial statements (PDF) — one or more",
        type="pdf",
        accept_multiple_files=True,
    )
    st.caption(f"Spreads template: `{os.path.basename(st.session_state['template_path'])}` (fixed, bundled with the app)")

    run_disabled = not pdf_files
    if st.button("Run extraction", disabled=run_disabled, type="primary"):
        _run_extraction(pdf_files, DEFAULT_MODEL)

    if not st.session_state["merged_years"]:
        st.info("Upload the borrower's PDFs, then click **Run extraction**.")
        return

    st.header("2. Company details")
    c1, c2 = st.columns(2)
    st.session_state["company_name"] = c1.text_input("Company name", st.session_state["company_name"])
    st.session_state["auditor_name"] = c2.text_input("Auditor name & grade", st.session_state["auditor_name"])

    st.header("3. Review & approve")
    st.caption(
        "Edit any value to override the extraction. Rows flagged MISSING/OTHER/NETTED "
        "carry a note explaining why — check the source page before overriding."
    )
    years = st.session_state["merged_years"]
    tabs = st.tabs([f"FYE {y.fye_date} ({y.nature_of_financials})" for y in years])
    for tab, year in zip(tabs, years):
        with tab:
            _render_review_tab(year)

    st.header("4. Generate workbook")
    if st.button("Generate filled workbook", type="primary"):
        for year in years:
            year.values = dict(st.session_state["edited_values"][year.fye_date])

        output_path = os.path.join(_job_dir(), "analysis.xlsx")
        fill_warnings = fill_workbook(
            st.session_state["template_path"],
            years,
            st.session_state["company_name"],
            st.session_state["auditor_name"],
            output_path,
        )
        for w in fill_warnings:
            st.warning(w)
        st.session_state["generated_workbook_path"] = output_path
        st.success("Workbook generated.")

    output_path = st.session_state.get("generated_workbook_path")
    if output_path and os.path.exists(output_path):
        file_name = f"{st.session_state['company_name'].replace(' ', '_')}_analysis.xlsx"
        with open(output_path, "rb") as f:
            st.download_button(
                "Download filled .xlsx",
                data=f.read(),
                file_name=file_name,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )

        st.header("5. Email the report")
        recipient_email = st.text_input("Recipient email address", key="recipient_email")
        if st.button("Send by email"):
            if not recipient_email or "@" not in recipient_email:
                st.error("Enter a valid recipient email address first.")
            else:
                try:
                    with st.spinner(f"Sending to {recipient_email}..."):
                        send_workbook_email(
                            recipient_email,
                            output_path,
                            st.session_state["company_name"],
                        )
                    st.success(f"Report emailed to {recipient_email}.")
                except EmailNotConfigured as e:
                    st.error(str(e))
                except Exception as e:
                    st.error(f"Failed to send email: {e}")


if __name__ == "__main__":
    main()
