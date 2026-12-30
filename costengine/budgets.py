"""Monthly budgets and alerts, based on both billed and forecast spend."""

from __future__ import annotations

import pandas as pd

TOTAL = "Total"
OVER, FORECAST_OVER, WATCH, OK = "Over budget", "Forecast to exceed", "Close to limit", "On track"
SEVERITY = {OVER: 0, FORECAST_OVER: 1, WATCH: 2, OK: 3}


def suggest_budgets(by_service: pd.DataFrame, margin: float = 1.08) -> pd.DataFrame:
    """Starting point: average of the last three complete months plus a margin."""
    last = by_service.index[-1]
    monthly = by_service.groupby(by_service.index.to_period("M")).sum()
    if last != last + pd.offsets.MonthEnd(0):
        monthly = monthly.iloc[:-1]
    if monthly.empty:
        monthly = by_service.groupby(by_service.index.to_period("M")).sum()
    average = monthly.tail(3).mean() * margin
    budgets = pd.concat([pd.Series({TOTAL: average.sum()}), average.sort_values(ascending=False)])
    return pd.DataFrame({"scope": budgets.index, "monthly_budget": budgets.round(-1).to_numpy()})


def check(
    budgets: pd.DataFrame, by_service: pd.DataFrame, forecast: pd.DataFrame,
    watch_at: float = 0.97,
) -> pd.DataFrame:
    """Status of each budget for the month being billed, most urgent first.

    `forecast` has one column per service. If the billed data ends on the last day of a month,
    the check covers the month that follows.
    """
    month = forecast.index[0].to_period("M")
    actual = by_service[by_service.index.to_period("M") == month]
    ahead = forecast[forecast.index.to_period("M") == month]
    rows = []
    for b in budgets.dropna().itertuples():
        limit = float(b.monthly_budget)
        if limit <= 0:
            continue
        if b.scope == TOTAL:
            spent, future = actual.sum(axis=1), ahead.sum(axis=1)
        elif b.scope in by_service.columns:
            spent, future = actual[b.scope], ahead[b.scope]
        else:
            continue
        path = pd.concat([spent, future]).cumsum()
        projected = float(path.iloc[-1])
        billed = float(spent.sum())
        crossed = path[path > limit]
        if billed > limit:
            status = OVER
        elif projected > limit:
            status = FORECAST_OVER
        elif projected >= watch_at * limit:
            status = WATCH
        else:
            status = OK
        rows.append({
            "scope": b.scope, "status": status, "budget": limit, "billed": billed,
            "projected": projected, "used": billed / limit, "projected_use": projected / limit,
            "crosses_on": crossed.index[0] if len(crossed) else pd.NaT,
        })
    columns = ["scope", "status", "budget", "billed", "projected", "used", "projected_use",
               "crosses_on"]
    out = pd.DataFrame(rows, columns=columns)
    out["crosses_on"] = pd.to_datetime(out["crosses_on"])
    order = out["status"].map(SEVERITY)
    return out.assign(_o=order).sort_values(
        ["_o", "projected_use"], ascending=[True, False], ignore_index=True
    ).drop(columns="_o")
