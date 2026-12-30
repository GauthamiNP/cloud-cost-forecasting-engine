"""Shared state, caching and chart styling for the dashboard."""

from __future__ import annotations

import hashlib
import io

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from costengine import anomaly, budgets, forecasting, generator, ingest, recommend
from costengine.store import BillingStore

LIGHT = {
    "surface": "#ffffff", "ink": "#191919", "muted": "#666666", "grid": "#e6e6e6",
    "other": "#a3a3a3", "band": "rgba(37,125,224,0.16)", "critical": "#dc3c3d",
    "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"],
}
DARK = {
    "surface": "#191919", "ink": "#efefef", "muted": "#9c9c9c", "grid": "#333333",
    "other": "#7a7a7a", "band": "rgba(51,140,237,0.24)", "critical": "#dc3c3d",
    "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"],
}
OTHER = "Other services"
STATUS_ICON = {
    budgets.OVER: "🔴", budgets.FORECAST_OVER: "🟠", budgets.WATCH: "🟡", budgets.OK: "🟢",
}
DEMO_BUDGETS = {budgets.TOTAL: 75_000, "AmazonSageMaker": 8_000}


def palette() -> dict:
    return DARK if st.context.theme.type == "dark" else LIGHT


# --- Data ---------------------------------------------------------------------------------------


@st.cache_resource(show_spinner="Generating demo billing data…")
def _demo() -> tuple[BillingStore, pd.DataFrame]:
    items, incidents = generator.generate()
    return BillingStore(ingest.normalize(items)[0]), incidents


def use_upload(data: bytes, name: str) -> ingest.IngestReport:
    """Load an uploaded file for this browser session only."""
    source = io.BytesIO(data)
    source.name = name
    tidy, report = ingest.read_csv(source)
    st.session_state.upload = {
        "store": BillingStore(tidy), "id": hashlib.sha256(data).hexdigest(), "name": name,
    }
    for key in ("model", "budgets"):
        st.session_state.pop(key, None)
    return report


def use_demo() -> None:
    for key in ("upload", "model", "budgets"):
        st.session_state.pop(key, None)


def is_demo() -> bool:
    return "upload" not in st.session_state


def dataset() -> tuple[BillingStore, str]:
    """The active store and an id that keys every cache below."""
    if is_demo():
        return _demo()[0], "demo"
    return st.session_state.upload["store"], st.session_state.upload["id"]


def demo_incidents() -> pd.DataFrame:
    return _demo()[1]


@st.cache_data(max_entries=20, show_spinner="Comparing models on past months…")
def backtest(_store: BillingStore, data_id: str, scope: str) -> pd.DataFrame:
    return forecasting.backtest(series(_store, scope))


def series(store: BillingStore, scope: str) -> pd.Series:
    return store.daily() if scope == budgets.TOTAL else store.daily(service=[scope])


@st.cache_data(max_entries=60, show_spinner="Forecasting…")
def forecast(_store: BillingStore, data_id: str, scope: str, model: str,
             months_ahead: int = 2) -> pd.DataFrame:
    y = series(_store, scope)
    horizon = forecasting.horizon_to_month_end(y.index[-1], months_ahead)
    return forecasting.add_range(
        forecasting.predict(y, model, horizon), backtest(_store, data_id, scope), model
    )


@st.cache_data(max_entries=20, show_spinner="Forecasting each service…")
def service_forecast(_store: BillingStore, data_id: str, model: str) -> pd.DataFrame:
    total = forecast(_store, data_id, budgets.TOTAL, model)["forecast"]
    return forecasting.forecast_services(_store.daily_by("service"), model, total)


@st.cache_data(max_entries=20, show_spinner="Looking for unusual spend…")
def anomalies(_store: BillingStore, data_id: str, sensitivity: str, min_impact: float):
    flags = anomaly.detect(_store.daily_by("service", "region"), sensitivity, min_impact)
    return flags, anomaly.group_incidents(flags)


@st.cache_data(max_entries=10)
def savings(_store: BillingStore, data_id: str) -> pd.DataFrame:
    return recommend.recommendations(_store)


def active_model(store: BillingStore, data_id: str) -> str:
    """The model chosen on the Forecast page, or the one with the lowest backtest RMSE."""
    return st.session_state.get("model") or best_model(store, data_id, budgets.TOTAL)


def best_model(store: BillingStore, data_id: str, scope: str) -> str:
    return forecasting.score(backtest(store, data_id, scope))["model"].iloc[0]


def active_budgets(store: BillingStore) -> pd.DataFrame:
    if "budgets" not in st.session_state:
        table = budgets.suggest_budgets(store.daily_by("service"))
        if is_demo():
            table["monthly_budget"] = (
                table["scope"].map(DEMO_BUDGETS).fillna(table["monthly_budget"])
            )
        st.session_state.budgets = table
    return st.session_state.budgets


def budget_status(store: BillingStore, data_id: str) -> pd.DataFrame:
    return budgets.check(active_budgets(store), store.daily_by("service"),
                         service_forecast(store, data_id, active_model(store, data_id)))


def require_history(store: BillingStore) -> None:
    """Stop the page with an explanation when there is too little data to forecast."""
    lo, hi = store.date_range()
    days = (hi - lo).days + 1
    need = forecasting.MIN_HISTORY + forecasting.BACKTEST_HORIZON
    if days < need:
        st.info(f"This page needs at least {need} days of billing data. "
                f"The loaded file covers {days}.")
        st.stop()


# --- Formatting and charts ----------------------------------------------------------------------


def money(value: float) -> str:
    """Dollar amount for Markdown, with the sign escaped so it is not read as LaTeX."""
    return f"{'-' if value < 0 else ''}\\${abs(value):,.0f}"


def metric_money(value: float) -> str:
    return f"{'-' if value < 0 else ''}${abs(value):,.0f}"


def service_colors(store: BillingStore) -> dict[str, str]:
    """Fixed colour per service, by all-time spend, so filters never repaint a service."""
    p = palette()
    ranked = store.values("service")
    colors = dict(zip(ranked, p["series"], strict=False))
    return {s: colors.get(s, p["other"]) for s in [*ranked, OTHER]}


def fold_other(wide: pd.DataFrame, store: BillingStore) -> pd.DataFrame:
    """Keep the services that have their own colour and add up the rest."""
    ranked = store.values("service")
    keep = [s for s in ranked[:len(LIGHT["series"])] if s in wide.columns]
    rest = [s for s in wide.columns if s not in keep]
    out = wide[keep].copy()
    if rest:
        out[OTHER] = wide[rest].sum(axis=1)
    return out


def show(fig: go.Figure, key: str, height: int = 340, legend: bool = True) -> None:
    p = palette()
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=36 if legend else 10, b=8),
        paper_bgcolor=p["surface"], plot_bgcolor=p["surface"],
        font=dict(family="Source Sans, Source Sans Pro, sans-serif", size=13, color=p["muted"]),
        showlegend=legend, bargap=0.25,
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title_text="",
                    traceorder="normal", font=dict(color=p["ink"])),
        hoverlabel=dict(bgcolor=p["surface"], bordercolor=p["grid"], font_color=p["ink"]),
    )
    fig.update_xaxes(showgrid=False, zeroline=False, linecolor=p["grid"], automargin=True, ticks="")
    fig.update_yaxes(gridcolor=p["grid"], zeroline=False, automargin=True, ticks="")
    st.plotly_chart(fig, theme=None, key=key, width="stretch",
                    config={"displayModeBar": False})


def fit_to_daily(fig: go.Figure, *values: pd.Series) -> None:
    """Scale the axis to ordinary days when a large fee is billed on the 1st of each month."""
    y = pd.concat(values)
    first = y[y.index.day == 1]
    rest = y[y.index.day != 1]
    if len(first) and len(rest) and first.median() > 1.5 * rest.max():
        pad = 0.15 * (rest.max() - rest.min())
        fig.update_yaxes(range=[max(rest.min() - pad, 0), rest.max() + pad])
        st.caption(f"Days on the 1st include monthly fees, about {money(first.median())} in all, "
                   "and run off the top of this chart.")


def line(x, y, name: str, color: str, dash: str | None = None) -> go.Scatter:
    return go.Scatter(x=x, y=y, name=name, mode="lines",
                      line=dict(color=color, width=2, dash=dash),
                      hovertemplate="$%{y:,.0f}")
