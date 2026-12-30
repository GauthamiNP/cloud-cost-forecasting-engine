"""What-if scenarios applied on top of a per-service forecast."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Scenario:
    """Changes that take effect on `start`. Percentages are fractions: 0.2 means +20%."""

    start: pd.Timestamp
    traffic: float = 0.0  # change applied to every usage-based service
    usage: dict[str, float] = field(default_factory=dict)  # extra change per service
    price: dict[str, float] = field(default_factory=dict)  # discount per service, 0.27 = 27% off
    new_daily_cost: float = 0.0  # a new workload, in dollars per day


def simulate(
    forecast: pd.DataFrame, scenario: Scenario, fixed: tuple[str, ...] = ()
) -> pd.DataFrame:
    """Return the per-service forecast under the scenario. `fixed` services ignore traffic."""
    out = forecast.copy()
    live = out.index >= scenario.start
    for service in out.columns:
        factor = 1.0 if service in fixed else 1.0 + scenario.traffic
        factor *= 1.0 + scenario.usage.get(service, 0.0)
        discount = scenario.price.get(service, 0.0)
        if not 0 <= discount <= 1:
            raise ValueError(f"Discount for {service} must be between 0 and 1.")
        out.loc[live, service] *= max(factor, 0.0) * (1.0 - discount)
    if scenario.new_daily_cost:
        out["New workload"] = 0.0
        out.loc[live, "New workload"] = scenario.new_daily_cost
    return out
