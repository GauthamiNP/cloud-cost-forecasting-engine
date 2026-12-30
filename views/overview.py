import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ui
from costengine import forecasting

store, data_id = ui.dataset()
first, last = store.date_range()
colors = ui.service_colors(store)

st.title("Cloud spend overview")

if (last - first).days + 1 >= forecasting.MIN_HISTORY + forecasting.BACKTEST_HORIZON:
    model = ui.active_model(store, data_id)
    ahead = ui.forecast(store, data_id, "Total", model)
    outlook = forecasting.monthly_outlook(store.daily(), ahead)
    month = (last + pd.Timedelta(days=1)).to_period("M")
    now, before = outlook.loc[month], outlook["total"].get(month - 1)
    alerts = ui.budget_status(store, data_id)
    urgent = alerts[alerts["status"].isin(["Over budget", "Forecast to exceed"])]
    _, incidents = ui.anomalies(store, data_id, "Medium", 5.0)
    recent = incidents[incidents["end"] > last - pd.Timedelta(days=14)]
    a, b, c, d = st.columns(4)
    a.metric(f"Billed in {month:%B}", ui.metric_money(now["billed"]), border=True, height="stretch")
    change = f"{now['total'] / before - 1:+.1%} vs {month - 1:%B}" if before else None
    b.metric(f"Forecast for {month:%B}", ui.metric_money(now["total"]), change,
             delta_color="inverse", border=True, height="stretch")
    c.metric("Budgets at risk", len(urgent),
             ", ".join(urgent["scope"].head(2)) or None, delta_color="off", delta_arrow="off",
             border=True, height="stretch")
    d.metric("Anomalies, last 14 days", len(recent),
             f"{ui.metric_money(recent['extra_cost'].sum())} above normal" if len(recent) else None,
             delta_color="off", delta_arrow="off", border=True, height="stretch")

year_ago = (last - pd.DateOffset(months=12)).replace(day=1)
f1, f2, f3, f4 = st.columns([2, 2, 2, 1.4])
span = f1.date_input("Dates", (max(first, year_ago), last), first, last)
regions = f2.multiselect("Regions", store.values("region"), placeholder="All regions")
envs = f3.multiselect("Environments", store.values("environment"), placeholder="All environments")
grain = f4.segmented_control("Group by", ["Day", "Month"], default="Month") or "Month"
if len(span) != 2:
    st.info("Pick an end date to update the charts.")
    st.stop()
where = dict(start=span[0], end=span[1], region=regions, environment=envs)

wide = store.daily_by("service", **where)
if wide.empty or not wide.to_numpy().any():
    st.info("No spend matches these filters.")
    st.stop()
wide = ui.fold_other(wide, store)
p = ui.palette()

st.subheader("Spend by service")
if grain == "Month":
    wide = wide.groupby(wide.index.to_period("M")).sum()
    wide.index = wide.index.to_timestamp()
fig = go.Figure()
for service in wide.columns:
    if grain == "Month":
        fig.add_bar(x=wide.index, y=wide[service], name=service,
                    marker=dict(color=colors[service], line=dict(color=p["surface"], width=1)),
                    hovertemplate="$%{y:,.0f}")
    else:
        fig.add_scatter(x=wide.index, y=wide[service], name=service, stackgroup="one",
                        mode="lines", line=dict(width=0.5, color=p["surface"]),
                        fillcolor=colors[service], hovertemplate="$%{y:,.0f}")
fig.update_layout(barmode="stack", hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
if grain == "Month":
    fig.update_xaxes(tickformat="%b %Y", hoverformat="%B %Y")
ui.show(fig, "by-service", 400)

left, right = st.columns(2)
with left:
    st.subheader("Top cost drivers")
    totals = store.totals("usage_type", **where).head(10)[::-1]
    fig = go.Figure(go.Bar(
        x=totals.values, y=totals.index, orientation="h", marker_color=p["series"][0],
        text=[ui.metric_money(v) for v in totals], textposition="outside", cliponaxis=False,
        textfont_color=p["ink"], hovertemplate="%{y}: $%{x:,.0f}<extra></extra>"))
    fig.update_xaxes(visible=False, range=[0, totals.max() * 1.4])
    fig.update_yaxes(showgrid=False)
    ui.show(fig, "drivers", 380, legend=False)
with right:
    st.subheader("Service and region")
    grid = store.daily_by("service", "region", **where).sum().unstack(fill_value=0.0)
    grid = grid.loc[grid.sum(axis=1).sort_values().index,
                    grid.sum().sort_values(ascending=False).index]
    ramp = (["#ffffff", "#9dc8f7", "#257de0", "#0e3d7e"] if p is ui.LIGHT
            else ["#191919", "#0e3d7e", "#257de0", "#9dc8f7"])
    fig = go.Figure(go.Heatmap(
        z=grid.to_numpy(), x=grid.columns, y=grid.index, colorscale=ramp, xgap=2, ygap=2,
        colorbar=dict(tickprefix="$", thickness=10, outlinewidth=0),
        hovertemplate="%{y} in %{x}: $%{z:,.0f}<extra></extra>"))
    fig.update_xaxes(tickangle=0, tickfont_size=10)
    fig.update_yaxes(showgrid=False)
    ui.show(fig, "heat", 380, legend=False)

with st.expander("View as a table"):
    st.dataframe(wide.rename_axis("Date").round(2), width="stretch")
