import plotly.graph_objects as go
import streamlit as st

import ui
from costengine import anomaly

store, data_id = ui.dataset()
st.title("Spending anomalies")

c1, c2 = st.columns([2, 3])
sensitivity = c1.segmented_control(
    "Sensitivity", list(anomaly.SENSITIVITY), default="Medium",
    help="Higher finds smaller incidents and raises more false alarms.") or "Medium"
min_impact = c2.slider("Ignore anomalies below this extra cost per day", 0, 200, 5, 5,
                       format="$%d")
flags, incidents = ui.anomalies(store, data_id, sensitivity, float(min_impact))
if incidents.empty:
    st.info("Nothing unusual at this sensitivity. The detector needs about five weeks of history "
            "per service before it starts flagging days.")
    st.stop()

a, b, c = st.columns(3)
a.metric("Incidents", len(incidents), border=True)
b.metric("Spend above normal", ui.metric_money(incidents["extra_cost"].sum()), border=True)
if ui.is_demo():
    result = anomaly.evaluate(incidents, ui.demo_incidents())
    c.metric("Known incidents found", f"{result['recall']:.0%}", border=True,
             help=f"The demo data has {result['injected']} planted incidents. "
                  f"{result['precision']:.0%} of the incidents flagged here are real ones.")

st.subheader("Incidents")
st.caption("Select a row to see it against its expected cost.")
event = st.dataframe(
    incidents, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
    column_config={
        "service": "Service", "region": "Region",
        "start": st.column_config.DateColumn("Start", format="D MMM YYYY"),
        "end": st.column_config.DateColumn("End", format="D MMM YYYY"),
        "days": "Days flagged",
        "extra_cost": st.column_config.NumberColumn("Extra cost", format="dollar"),
        "times_expected": st.column_config.NumberColumn("Times normal", format="%.1f×"),
    },
)
rows = [r for r in event.selection.rows if r < len(incidents)]
row = incidents.iloc[rows[0] if rows else 0]

p = ui.palette()
st.subheader(f"{row['service']} in {row['region']}")
y = store.daily(service=[row["service"]], region=[row["region"]])
lo, hi = row["start"] - 45 * y.index.freq, row["end"] + 30 * y.index.freq
window = y[lo:hi]
hit = flags[(flags["service"] == row["service"]) & (flags["region"] == row["region"])
            & flags["date"].between(lo, hi)]
fig = go.Figure()
fig.add_trace(ui.line(window.index, window, "Billed", p["series"][0]))
fig.add_scatter(x=hit["date"], y=hit["expected"], mode="markers", name="Expected on flagged days",
                marker=dict(color=p["muted"], size=9, symbol="line-ew-open", line_width=2),
                hovertemplate="$%{y:,.0f}")
fig.add_scatter(x=hit["date"], y=hit["cost"], mode="markers", name="Flagged",
                marker=dict(color=p["critical"], size=10, symbol="diamond",
                            line=dict(color=p["surface"], width=2)),
                hovertemplate="$%{y:,.0f}")
fig.update_layout(hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f", rangemode="tozero")
fig.update_xaxes(hoverformat="%a %d %b %Y")
ui.show(fig, "incident", 340)

usage = store.daily_by("usage_type", start=row["start"], end=row["end"],
                       service=[row["service"]], region=[row["region"]]).mean()
before = store.daily_by("usage_type", start=row["start"] - 28 * y.index.freq,
                        end=row["start"] - y.index.freq, service=[row["service"]],
                        region=[row["region"]]).mean()
jump = usage.sub(before, fill_value=0.0)
if jump.max() > 0:
    st.markdown(f"Most of the increase came from **{jump.idxmax()}**, up {ui.money(jump.max())} "
                "a day on the four weeks before.")
if ui.is_demo():
    truth = ui.demo_incidents()
    match = truth[(truth["service"] == row["service"]) & (truth["region"] == row["region"])
                  & (truth["start"] <= row["end"]) & (truth["end"] >= row["start"])]
    if len(match):
        st.caption(f"Planted in the demo data as: {match['cause'].iloc[0]}.")
