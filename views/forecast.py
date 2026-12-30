import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ui
from costengine import forecasting
from costengine.budgets import TOTAL

store, data_id = ui.dataset()
st.title("Cost forecast")
ui.require_history(store)

c1, c2 = st.columns([2, 3])
scope = c1.selectbox("Forecast", [TOTAL, *store.values("service")],
                     format_func=lambda s: "Total spend" if s == TOTAL else s)
y = ui.series(store, scope)
results = ui.backtest(store, data_id, scope)
scores = forecasting.score(results)
best = scores["model"].iloc[0]
options = ["Best"] + list(forecasting.MODELS)
picked = c2.segmented_control(
    "Model", options, default=st.session_state.get("model") or "Best",
    format_func=lambda m: f"Best ({best})" if m == "Best" else m,
    help="Your choice is also used for budgets and what-if scenarios.",
) or "Best"
st.session_state.model = None if picked == "Best" else picked
model = best if picked == "Best" else picked

ahead = ui.forecast(store, data_id, scope, model)
outlook = forecasting.monthly_outlook(y, ahead)
months = outlook[outlook["forecast"] > 0]
for col, (month, row) in zip(st.columns(3), months.head(3).iterrows(), strict=False):
    col.metric(f"{month:%B %Y}", ui.metric_money(row["total"]), border=True,
               help="Billed so far plus forecast.")
    col.caption(f"Likely range {ui.money(row['low'])} to {ui.money(row['high'])}")

p = ui.palette()
st.subheader("Daily")
recent = y.tail(120)
fig = go.Figure()
fig.add_scatter(x=[*ahead.index, *ahead.index[::-1]], y=[*ahead["high"], *ahead["low"][::-1]],
                fill="toself", fillcolor=p["band"], line=dict(width=0), name="80% range",
                hoverinfo="skip")
fig.add_trace(ui.line(recent.index, recent, "Billed", p["muted"]))
fig.add_trace(ui.line(ahead.index, ahead["forecast"], f"Forecast ({model})", p["series"][0]))
fig.update_layout(hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
fig.update_xaxes(hoverformat="%a %d %b %Y")
ui.fit_to_daily(fig, recent, ahead["forecast"], ahead["high"], ahead["low"])
ui.show(fig, "daily", 380)

st.subheader("Monthly")
m = outlook.tail(15)
x = m.index.to_timestamp()
fig = go.Figure()
line = dict(color=p["surface"], width=1)
fig.add_bar(x=x, y=m["billed"], name="Billed", marker=dict(color=p["other"], line=line),
            hovertemplate="$%{y:,.0f}")
fig.add_bar(x=x, y=m["forecast"], name="Forecast", marker=dict(color=p["series"][0], line=line),
            hovertemplate="$%{y:,.0f}")
fig.update_layout(barmode="stack", hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
fig.update_xaxes(tickformat="%b %Y", hoverformat="%B %Y")
ui.show(fig, "monthly", 320)

st.subheader("How accurate is each model?")
folds = results["fold"].nunique()
st.caption(
    f"Each model was trained on the past only and asked to predict the next "
    f"{forecasting.BACKTEST_HORIZON} days, {folds} times. Lower is better. Seasonal naive repeats "
    "the last four weeks and is the baseline to beat."
)
st.dataframe(
    scores.rename(columns={"model": "Model", "Period total error": "30-day total error"}),
    hide_index=True, width="stretch",
    column_config={
        "MAE": st.column_config.NumberColumn(format="dollar", help="Average daily miss."),
        "RMSE": st.column_config.NumberColumn(format="dollar", help="Punishes large misses more."),
        "MAPE": st.column_config.NumberColumn(format="%.1f%%", help="Average daily miss in %."),
        "30-day total error": st.column_config.NumberColumn(
            format="%.1f%%", help="How far off the whole 30-day bill was."),
    },
)
g = results[results["model"] == model]
fig = go.Figure()
fig.add_trace(ui.line(g["date"], g["actual"], "Billed", p["muted"]))
fig.add_trace(ui.line(g["date"], g["predicted"], f"{model}, predicted in advance", p["series"][0]))
fig.update_layout(hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
fig.update_xaxes(hoverformat="%a %d %b %Y")
by_date = g.set_index("date")
ui.fit_to_daily(fig, by_date["actual"], by_date["predicted"])
ui.show(fig, "backtest", 300)

table = ahead.round(2).rename_axis("date")
with st.expander("View the forecast as a table"):
    st.dataframe(table.rename(index=lambda d: pd.Timestamp(d).date()), width="stretch")
st.download_button("Download forecast (CSV)", table.to_csv(), f"forecast-{scope}.csv", "text/csv")
