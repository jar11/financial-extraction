"""Streamlit UI (blueprint §12, minimal single-page skeleton version).

Skeleton scope: one screen — upload, run, download. The full 5-screen spec
(Review & Approve human-in-the-loop, formula library, etc.) is an extension
point once the pipeline itself is validated end-to-end.
"""
from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

import streamlit as st

from pipeline.jobstore import read_json
from pipeline.orchestrator import run_job

st.set_page_config(page_title="Financial Statement Extraction", layout="wide")
st.title("Financial Statement Extraction")
st.caption(
    "Upload an audited financial statement (native-text PDF) to extract balance sheet "
    "line items, validate them, apply lending ratios, and download an Excel workbook. "
    "Skeleton build: native-text PDF only — no OCR/Excel routes yet."
)

uploaded_files = st.file_uploader(
    "Upload financial statement PDF(s)", type=["pdf"], accept_multiple_files=True
)

if uploaded_files and st.button("Run extraction", type="primary"):
    job_id = f"j_{uuid.uuid4().hex[:10]}"
    tmp_dir = Path(tempfile.mkdtemp())
    file_paths = []
    for uploaded in uploaded_files:
        dest = tmp_dir / uploaded.name
        dest.write_bytes(uploaded.getbuffer())
        file_paths.append(str(dest))

    with st.status("Running extraction pipeline...", expanded=True) as status:
        st.write("Reading files, finding statements, extracting, checking the numbers add up...")
        try:
            out_path = run_job(job_id, file_paths)
        except Exception as exc:  # noqa: BLE001 - surface any pipeline failure to the analyst
            status.update(label="Failed", state="error")
            st.exception(exc)
            st.stop()
        status.update(label="Done", state="complete")

    st.success(f"Extraction complete — job {job_id}")
    with open(out_path, "rb") as f:
        st.download_button(
            "Download Excel workbook",
            f,
            file_name=out_path.name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    stage4 = read_json(Path("jobs") / job_id / "stage4.json")
    st.subheader("Extracted line items")
    st.json(stage4, expanded=False)
