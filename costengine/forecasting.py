"""Daily cost forecasts, rolling backtests and month-end outlooks."""

from __future__ import annotations

import logging
import warnings
from collections.abc import Callable

import numpy as np
import pandas as pd

MIN_HISTORY = 90
BACKTEST_HORIZON = 30
INTERVAL = (0.10, 0.90)  # an 80% range
STEP_BUCKETS = (0, 7, 14, BACKTEST_HORIZON)

for _name in ("cmdstanpy", "prophet"):
    logging.getLogger(_name).setLevel(logging.ERROR)


# --- Shared preparation -------------------------------------------------------------------------


def split_month_start(y: pd.Series) -> tuple[pd.Series, float]:
    """Separate a recurring fee billed on the 1st (support plans, reservations) from daily usage.

    Returns the series without the fee and the fee to expect on future month starts.
    """
    adjusted = y.copy()
    excess = {}
    for day in y.index[y.index.day == 1]:
        near = y[(y.index >= day - pd.Timedelta(days=3)) & (y.index <= day + pd.Timedelta(days=3))]
        near = near.drop(day)
        if len(near) >= 3:
            excess[day] = y[day] - near.median()
    recent = pd.Series(excess, dtype=float).tail(3)
    level = max(float(y.tail(90).median()), 0.0)
    if len(recent) < 2 or recent.min() <= max(0.25 * level, 0.01):
        return adjusted, 0.0
    for day, value in excess.items():
        adjusted[day] = y[day] - max(value, 0.0)
    return adjusted, float(recent.iloc[-1])


def clean_spikes(y: pd.Series, threshold: float = 6.0) -> pd.Series:
    """Replace one-off spikes with the typical value for that weekday, so models ignore them."""
    typical = y.groupby(y.index.day_of_week).transform(
        lambda s: s.rolling(7, center=True, min_periods=3).median()
    ).fillna(y)
    residual = y - typical
    scale = 1.4826 * float((residual - residual.median()).abs().median())
    if scale <= 0:
        return y
    return y.where(residual.abs() <= threshold * scale, typical)


# --- Models: each takes a clean daily series and returns `horizon` predictions ------------------


def seasonal_naive(y: pd.Series, horizon: int) -> np.ndarray:
    """Baseline: next week looks like the average of the last four weeks, by weekday."""
    recent = y.tail(28)
    by_day = recent.groupby(recent.index.day_of_week).mean()
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=horizon)
    return by_day.reindex(future.day_of_week).to_numpy()


def arima(y: pd.Series, horizon: int) -> np.ndarray:
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    recent = y.tail(365)
    scale = float(recent.mean())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = SARIMAX(
            (recent / scale).to_numpy(), order=(1, 1, 1), seasonal_order=(0, 1, 1, 7),
        ).fit(disp=False, maxiter=80)
    return np.asarray(fit.forecast(horizon)) * scale


def prophet(y: pd.Series, horizon: int) -> np.ndarray:
    from prophet import Prophet

    model = Prophet(
        weekly_seasonality=True,
        yearly_seasonality=len(y) >= 730,
        daily_seasonality=False,
        seasonality_mode="multiplicative",
        uncertainty_samples=0,
    )
    model.fit(pd.DataFrame({"ds": y.index, "y": y.to_numpy()}))
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=horizon)
    return model.predict(pd.DataFrame({"ds": future}))["yhat"].to_numpy()


def _xgb_row(history: np.ndarray, date: pd.Timestamp) -> tuple[list[float], float]:
    """Features for one day, all relative to the trailing 28-day average."""
    level = history[-28:].mean()
    lags = [history[-k] / level for k in (1, 2, 7, 14, 21, 28)]
    return [*lags, history[-7:].mean() / level, date.day_of_week, date.day], level


def xgboost(y: pd.Series, horizon: int) -> np.ndarray:
    """Gradient boosting on ratios to the recent level.

    Trees cannot extrapolate a trend, so the model learns "how far above the last 28 days is
    tomorrow" and is rolled forward one day at a time.
    """
    from xgboost import XGBRegressor

    values = y.to_numpy(dtype=float)
    rows, targets = [], []
    for t in range(28, len(values)):
        features, level = _xgb_row(values[:t], y.index[t])
        if level > 0:
            rows.append(features)
            targets.append(values[t] / level)
    model = XGBRegressor(
        n_estimators=250, max_depth=3, learning_rate=0.04, subsample=0.8, colsample_bytree=0.8,
        min_child_weight=5, reg_lambda=2.0, random_state=0, n_jobs=1,
    )
    model.fit(np.array(rows), np.array(targets))
    history = values.copy()
    for step in range(1, horizon + 1):
        features, level = _xgb_row(history, y.index[-1] + pd.Timedelta(days=step))
        history = np.append(history, float(model.predict(np.array([features]))[0]) * level)
    return history[-horizon:]


MODELS: dict[str, Callable[[pd.Series, int], np.ndarray]] = {
    "ARIMA": arima,
    "Prophet": prophet,
    "XGBoost": xgboost,
    "Seasonal naive": seasonal_naive,
}
BASELINE = "Seasonal naive"


# --- Forecast and evaluation --------------------------------------------------------------------


def predict(y: pd.Series, model: str, horizon: int) -> pd.Series:
    """Point forecast for the days after `y` ends."""
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=horizon)
    usage, fee = split_month_start(y)
    usage = clean_spikes(usage)
    # Start at the first day with spend, so a service that launched late has no false zeros.
    active = usage[usage > 0.005]
    if len(active) and (usage.tail(28) > 0.005).any():
        usage = usage[active.index[0]:]
        name = model if len(usage) >= MIN_HISTORY and usage.tail(28).min() > 0 else BASELINE
        values = np.clip(MODELS[name](usage, horizon), 0, None)
    else:
        values = np.zeros(horizon)
    return pd.Series(values + np.where(future.day == 1, fee, 0.0), index=future, name="forecast")


def backtest(
    y: pd.Series, models: list[str] | None = None, folds: int = 6,
    horizon: int = BACKTEST_HORIZON,
) -> pd.DataFrame:
    """Rolling-origin backtest: train on the past only, predict the next `horizon` days."""
    if len(y) < MIN_HISTORY + horizon:
        raise ValueError(
            f"Need at least {MIN_HISTORY + horizon} days of history, got {len(y)}."
        )
    folds = min(folds, (len(y) - MIN_HISTORY) // horizon)
    parts = []
    for fold in range(folds):
        cut = len(y) - horizon * (folds - fold)
        train, test = y.iloc[:cut], y.iloc[cut:cut + horizon]
        for name in models or list(MODELS):
            parts.append(pd.DataFrame({
                "model": name, "fold": fold + 1, "step": np.arange(1, horizon + 1),
                "date": test.index, "actual": test.to_numpy(),
                "predicted": predict(train, name, horizon).to_numpy(),
            }))
    return pd.concat(parts, ignore_index=True)


def score(results: pd.DataFrame) -> pd.DataFrame:
    """MAE, RMSE, MAPE and 30-day total error per model, best RMSE first."""
    rows = []
    for name, g in results.groupby("model"):
        error = g["actual"] - g["predicted"]
        nonzero = g["actual"].abs() > 0.01
        totals = g.groupby("fold")[["actual", "predicted"]].sum()
        rows.append({
            "model": name,
            "MAE": error.abs().mean(),
            "RMSE": float(np.sqrt((error**2).mean())),
            "MAPE": (error[nonzero] / g["actual"][nonzero]).abs().mean() * 100,
            "Period total error": (
                (totals["predicted"] - totals["actual"]).abs() / totals["actual"]
            ).mean() * 100,
        })
    return pd.DataFrame(rows).sort_values("RMSE", ignore_index=True)


def add_range(forecast: pd.Series, results: pd.DataFrame, model: str) -> pd.DataFrame:
    """Add an 80% range taken from how wrong this model was in the backtest at each distance."""
    g = results[results["model"] == model]
    ratio = ((g["actual"] - g["predicted"]) / g["predicted"].where(g["predicted"] > 0)).dropna()
    steps = np.arange(1, len(forecast) + 1)
    low, high = np.zeros(len(steps)), np.zeros(len(steps))
    for start, stop in zip(STEP_BUCKETS[:-1], STEP_BUCKETS[1:], strict=True):
        errors = ratio[(g["step"] > start) & (g["step"] <= stop)]
        if errors.empty:
            continue
        last = stop == STEP_BUCKETS[-1]
        mask = (steps > start) & ((steps <= stop) | last)
        # Past the backtested horizon, keep widening with the square root of distance.
        widen = np.sqrt(np.maximum(steps[mask] / stop, 1.0))
        low[mask] = min(errors.quantile(INTERVAL[0]), 0.0) * widen
        high[mask] = max(errors.quantile(INTERVAL[1]), 0.0) * widen
    return pd.DataFrame({
        "forecast": forecast,
        "low": (forecast * (1 + low)).clip(lower=0),
        "high": forecast * (1 + high),
    })


def forecast_services(by_service: pd.DataFrame, model: str, total: pd.Series) -> pd.DataFrame:
    """Forecast each service, then scale so that the services add up to the total forecast."""
    parts = pd.DataFrame(
        {s: predict(by_service[s], model, len(total)) for s in by_service.columns}
    )
    combined = parts.sum(axis=1)
    factor = (total / combined.where(combined > 0)).fillna(1.0)
    return parts.mul(factor, axis=0)


def horizon_to_month_end(last: pd.Timestamp, months_ahead: int = 1) -> int:
    """Days from the last billed day to the end of the month `months_ahead` later."""
    end = (last + pd.Timedelta(days=1)) + pd.offsets.MonthEnd(0) + pd.offsets.MonthEnd(months_ahead)
    return int((end.normalize() - last).days)


def monthly_outlook(actual: pd.Series, forecast: pd.DataFrame) -> pd.DataFrame:
    """Billed and forecast cost per calendar month.

    Daily ranges are summed as if errors all fall on the same side, so the range is cautious.
    """
    billed = actual.groupby(actual.index.to_period("M")).sum()
    ahead = forecast.groupby(forecast.index.to_period("M")).sum()
    out = pd.DataFrame({"billed": billed}).join(ahead, how="outer").fillna(0.0)
    out["total"] = out["billed"] + out["forecast"]
    out["low"] += out["billed"]
    out["high"] += out["billed"]
    return out
