import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ui
from costengine import recommend, simulate

store, data_id = ui.dataset()
st.title("What-if scenarios")
ui.require_history(store)

model = ui.active_model(store, data_id)
base = ui.service_forecast(store, data_id, model)
services = store.values("service")
# Services billed on only a few days are flat fees, so traffic does not move them.
active_days = (store.daily_by("service") > 0).mean()
fixed = tuple(active_days[active_days < 0.1].index)

left, right = st.columns([1, 2], gap="large")
with left:
    start = st.date_input("Changes start on", base.index[0], base.index[0], base.index[-1])
    traffic = st.slider("Traffic", -50, 100, 20, 5, format="%d%%",
                        help="Applies to every service except flat fees.")
    new_cost = st.number_input("New workload, dollars per day", 0, 100_000, 0, 50)
    ideas = ui.savings(store, data_id)
    chosen = st.multiselect(
        "Apply savings ideas", ideas.index, placeholder="None",
        format_func=lambda i: f"{ideas.title[i]} ({ideas.service[i]})")
    with st.expander("Change one service"):
        adjust = st.multiselect("Services", services, placeholder="Pick services")
        usage = {s: st.slider(f"{s} usage", -100, 200, 0, 5, format="%d%%") / 100 for s in adjust}

spend = store.daily_by("service").tail(recommend.WINDOW).sum()
saved = ideas.loc[chosen].groupby("service")["monthly_saving"].sum()
discount = {s: min(v / spend[s], 1.0) for s, v in saved.items() if spend[s] > 0}
scenario = simulate.Scenario(pd.Timestamp(start), traffic / 100, usage, discount, float(new_cost))
result = simulate.simulate(base, scenario, fixed)

with right:
    before, after = base.sum(axis=1), result.sum(axis=1)
    difference = after.sum() - before.sum()
    a, b, c = st.columns(3)
    a.metric("Forecast", ui.metric_money(before.sum()))
    b.metric("Scenario", ui.metric_money(after.sum()))
    c.metric("Difference", ui.metric_money(difference),
             f"{difference / before.sum():+.1%}" if before.sum() > 0 and difference else None,
             delta_color="inverse")
    st.caption(f"Total from {base.index[0]:%d %B} to {base.index[-1]:%d %B %Y}, using {model}.")
    p = ui.palette()
    fig = go.Figure()
    fig.add_trace(ui.line(before.index, before.cumsum(), "Forecast", p["muted"]))
    fig.add_trace(ui.line(after.index, after.cumsum(), "Scenario", p["series"][0]))
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(tickprefix="$", tickformat=",.0f")
    fig.update_xaxes(hoverformat="%a %d %b %Y")
    st.markdown("**Running total**")
    ui.show(fig, "scenario", 340)

    delta = result.sum().sub(base.sum(), fill_value=0.0)
    table = pd.DataFrame({"Forecast": base.sum(), "Scenario": result.sum(), "Change": delta})
    table = table.fillna(0.0).sort_values("Scenario", ascending=False).rename_axis("Service")
    st.dataframe(table, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="dollar") for c in table})
