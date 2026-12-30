import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ui
from costengine import budgets

store, data_id = ui.dataset()
st.title("Budgets and alerts")
ui.require_history(store)

status = ui.budget_status(store, data_id)
_, last = store.date_range()
month = (last + pd.Timedelta(days=1)).to_period("M")
alerts = status[status["status"].isin([budgets.OVER, budgets.FORECAST_OVER])]
for r in alerts.itertuples():
    name = "Total spend" if r.scope == budgets.TOTAL else r.scope
    if r.status == budgets.OVER:
        st.error(f"**{name} is over budget.** {ui.money(r.billed)} billed against "
                 f"{ui.money(r.budget)} for {month:%B}.", icon=":material/error:")
    else:
        st.warning(f"**{name} is forecast to exceed its budget on {r.crosses_on:%d %B}.** "
                   f"Projected {ui.money(r.projected)} against {ui.money(r.budget)}.",
                   icon=":material/warning:")
if alerts.empty and len(status):
    st.success(f"Every budget is on track for {month:%B}.", icon=":material/check_circle:")

p = ui.palette()
if len(status):
    st.subheader(f"{month:%B}: share of budget")
    s = status[::-1]
    fig = go.Figure()
    fig.add_bar(y=s["scope"], x=s["used"], orientation="h", name="Billed",
                marker=dict(color=p["series"][0], line=dict(color=p["surface"], width=1)),
                hovertemplate="%{x:.0%} billed")
    fig.add_bar(y=s["scope"], x=s["projected_use"] - s["used"], orientation="h", name="Forecast",
                marker=dict(color=p["band"], line=dict(color=p["surface"], width=1)),
                customdata=s["projected_use"], hovertemplate="%{customdata:.0%} by month end")
    fig.add_vline(x=1, line=dict(color=p["ink"], width=2))
    fig.update_layout(barmode="stack", hovermode="y unified")
    fig.update_xaxes(tickformat=".0%", range=[0, max(1.1, s["projected_use"].max() * 1.05)])
    ui.show(fig, "budget-use", 60 + 32 * len(s))

    view = status.assign(status=[f"{ui.STATUS_ICON[x]} {x}" for x in status["status"]])
    st.dataframe(
        view[["scope", "status", "budget", "billed", "projected", "crosses_on"]],
        hide_index=True, width="stretch",
        column_config={
            "scope": "Budget for", "status": "Status",
            "budget": st.column_config.NumberColumn("Budget", format="dollar"),
            "billed": st.column_config.NumberColumn("Billed so far", format="dollar"),
            "projected": st.column_config.NumberColumn("Projected", format="dollar"),
            "crosses_on": st.column_config.DateColumn("Crosses on", format="D MMM YYYY"),
        },
    )

st.subheader("Set monthly budgets")
st.caption("Suggested values are the average of the last three full months plus 8%. "
           "Changes last for this browser session; download them to keep them.")
with st.form("budget-form", border=False):
    edited = st.data_editor(
        ui.active_budgets(store), hide_index=True, num_rows="dynamic", width="stretch",
        column_config={
            "scope": st.column_config.SelectboxColumn(
                "Budget for", options=[budgets.TOTAL, *store.values("service")], required=True),
            "monthly_budget": st.column_config.NumberColumn(
                "Monthly budget", min_value=1, format="$%d", required=True),
        },
    )
    if st.form_submit_button("Save budgets", type="primary"):
        st.session_state.budgets = edited.dropna().drop_duplicates("scope", keep="last")
        st.rerun()
st.download_button("Download budgets (CSV)", ui.active_budgets(store).to_csv(index=False),
                   "budgets.csv", "text/csv")
