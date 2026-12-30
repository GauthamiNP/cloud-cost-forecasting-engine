"""Spending anomaly detection with an Isolation Forest over service and region series."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

WARMUP = 35
# Sensitivity -> (share of days the forest may flag, minimum deviation score)
SENSITIVITY = {"Low": (0.005, 9.0), "Medium": (0.01, 6.0), "High": (0.02, 4.5)}


def _features(y: pd.Series) -> pd.DataFrame:
    """Compare each day with what the previous weeks led us to expect. Uses past days only."""
    same_day = pd.concat([y.shift(7 * k) for k in range(1, 6)], axis=1).median(axis=1)
    level = y.shift(1).rolling(28, min_periods=14).median()
    prior_level = pd.concat([level.shift(7 * k) for k in range(1, 6)], axis=1).median(axis=1)
    drift = (level / prior_level.where(prior_level > 0)).clip(0.8, 1.25).fillna(1.0)
    expected = same_day * drift
    residual = (y - expected) / expected.where(expected > 0)
    centre = residual.shift(1).rolling(56, min_periods=14).median()
    spread = (residual.shift(1) - centre).abs().rolling(56, min_periods=14).median() * 1.4826
    return pd.DataFrame({
        "cost": y,
        "expected": expected,
        "deviation": (residual - centre.fillna(0)) / spread.clip(lower=0.015),
        "ratio": np.log((y / expected.where(expected > 0)).clip(lower=0.05)),
        "vs_yesterday": np.log((y / y.shift(1).where(y.shift(1) > 0)).clip(0.05, 20)),
    })


def detect(
    wide: pd.DataFrame, sensitivity: str = "Medium", min_impact: float = 5.0
) -> pd.DataFrame:
    """Flag unusually high days.

    `wide` holds daily cost with (service, region) columns. A day is flagged when the forest
    isolates it, it sits far above its own baseline, and the extra cost is at least `min_impact`.
    """
    share, min_deviation = SENSITIVITY[sensitivity]
    parts = []
    for service, region in wide.columns:
        y = wide[(service, region)]
        if (y > 0).mean() < 0.5:  # monthly fees have no daily baseline
            continue
        f = _features(y).iloc[WARMUP:].dropna()
        parts.append(f.assign(service=service, region=region))
    columns = ["date", "service", "region", "cost", "expected", "impact", "deviation", "score"]
    if not parts or sum(map(len, parts)) < 50:
        return pd.DataFrame(columns=columns)
    days = pd.concat(parts).rename_axis("date").reset_index()
    X = days[["deviation", "ratio", "vs_yesterday"]].clip(-50, 50)
    forest = IsolationForest(n_estimators=200, contamination=share, random_state=0).fit(X)
    days["score"] = -forest.score_samples(X)
    days["impact"] = days["cost"] - days["expected"]
    flagged = (
        (forest.predict(X) == -1)
        & (days["deviation"] >= min_deviation)
        & (days["impact"] >= min_impact)
    )
    return days.loc[flagged, columns].sort_values("date", ignore_index=True)


def group_incidents(flags: pd.DataFrame, max_gap: int = 2) -> pd.DataFrame:
    """Join flagged days of one service and region that are at most `max_gap` days apart."""
    rows = []
    for (service, region), g in flags.groupby(["service", "region"]):
        g = g.sort_values("date")
        run = (g["date"].diff().dt.days > max_gap).cumsum()
        for _, r in g.groupby(run):
            rows.append({
                "service": service, "region": region,
                "start": r["date"].min(), "end": r["date"].max(), "days": len(r),
                "extra_cost": r["impact"].sum(),
                "times_expected": r["cost"].sum() / r["expected"].sum(),
            })
    columns = ["service", "region", "start", "end", "days", "extra_cost", "times_expected"]
    out = pd.DataFrame(rows, columns=columns)
    return out.sort_values("start", ascending=False, ignore_index=True)


def evaluate(incidents: pd.DataFrame, truth: pd.DataFrame) -> dict[str, float]:
    """Compare detected incidents with the injected ones. A match is any overlap in time."""
    def overlaps(a, b) -> bool:
        return (a.service == b.service and a.region == b.region
                and a.start <= b.end and a.end >= b.start)

    found = sum(any(overlaps(i, t) for i in incidents.itertuples()) for t in truth.itertuples())
    correct = sum(any(overlaps(i, t) for t in truth.itertuples()) for i in incidents.itertuples())
    return {
        "injected": len(truth),
        "detected": len(incidents),
        "recall": found / len(truth) if len(truth) else float("nan"),
        "precision": correct / len(incidents) if len(incidents) else float("nan"),
    }
