import streamlit as st

import ui
from costengine import generator
from costengine.ingest import ALIASES, REQUIRED, IngestError


@st.cache_data(show_spinner="Preparing the file…")
def demo_csv() -> bytes:
    return generator.generate(start="2026-05-01")[0].to_csv(index=False).encode()


store, _ = ui.dataset()
st.title("Billing data")
st.write("Upload an AWS Cost and Usage Report as CSV or CSV.GZ, up to 100 MB. Files are held in "
         "memory for your browser session and are not saved.")

upload = st.file_uploader("Billing export", type=["csv", "gz"])
if upload is not None and st.button("Load this file", type="primary"):
    try:
        with st.spinner("Reading the file…"):
            st.session_state.report = ui.use_upload(upload.getvalue(), upload.name)
        st.rerun()
    except IngestError as exc:
        st.error(str(exc))

if not ui.is_demo():
    report = st.session_state.report
    st.success(f"Loaded {report.rows_kept:,} of {report.rows_read:,} rows from "
               f"{st.session_state.upload['name']}.")
    if report.rows_dropped:
        st.warning(f"{report.rows_dropped:,} rows were skipped because the date, service or cost "
                   "was missing or unreadable.")
    if report.missing_optional:
        st.info("Not in the file, so shown as unknown: " + ", ".join(report.missing_optional))
    if st.button("Go back to the demo data"):
        ui.use_demo()
        st.rerun()

st.subheader("What the loaded data contains")
st.dataframe(
    store.query("SELECT service, COUNT(DISTINCT region) AS regions, COUNT(DISTINCT usage_type) AS "
                "usage_types, SUM(cost) AS cost FROM line_items GROUP BY service "
                "ORDER BY cost DESC"),
    hide_index=True, width="stretch",
    column_config={"service": "Service", "regions": "Regions", "usage_types": "Usage types",
                   "cost": st.column_config.NumberColumn("Cost", format="dollar")},
)

st.subheader("Try the upload")
st.write("This synthetic export covers May to November 2026 in the AWS column format.")
if st.toggle("Prepare the sample file"):
    st.download_button("Download sample export (CSV)", demo_csv(), "sample-billing.csv",
                       "text/csv")

with st.expander("Accepted column names"):
    st.dataframe(
        [{"Field": k, "Required": k in REQUIRED, "Accepted names": ", ".join(v)}
         for k, v in ALIASES.items()], hide_index=True, width="stretch")
