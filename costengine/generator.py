"""Synthetic AWS Cost and Usage Report (CUR) data with known, labelled anomalies.

Rates are approximate public on-demand prices. The company, usage and incidents are made up.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

START = "2024-11-01"
END = "2026-11-18"  # mid-month on purpose, so there is a current month left to forecast
SEED = 7

ACCOUNTS = {"prod": "111111111111", "staging": "222222222222", "dev": "333333333333"}
# region: (share of traffic, price multiplier)
REGIONS = {
    "us-east-1": (0.46, 1.00),
    "us-west-2": (0.24, 1.00),
    "eu-west-1": (0.20, 1.10),
    "ap-south-1": (0.10, 1.06),
}


@dataclass(frozen=True)
class Usage:
    service: str
    usage_type: str
    unit: str
    rate: float
    daily_cost: float  # company-wide cost per day at the start of the period
    growth: float  # yearly growth, 0.3 = +30%
    weekend: float  # weekend level relative to a weekday, for production
    team: str
    term: str = "OnDemand"
    env_share: tuple[float, float, float] = (0.70, 0.17, 0.13)  # prod, staging, dev


PROD_ONLY = (1.0, 0.0, 0.0)

CATALOG = [
    Usage("AmazonEC2", "BoxUsage:m6i.xlarge", "Hrs", 0.192, 330, 0.28, 0.80, "platform"),
    Usage("AmazonEC2", "BoxUsage:c6i.2xlarge", "Hrs", 0.34, 130, 0.22, 0.74, "checkout"),
    Usage("AmazonEC2", "HeavyUsage:m6i.large", "Hrs", 0.0605, 95, 0.05, 1.0, "platform",
          "Reserved", PROD_ONLY),
    Usage("AmazonEC2", "EBS:VolumeUsage.gp2", "GB-Mo", 0.10, 62, 0.15, 1.0, "platform"),
    Usage("AmazonEC2", "EBS:VolumeUsage.gp3", "GB-Mo", 0.08, 24, 0.40, 1.0, "platform"),
    Usage("AmazonEC2", "NatGateway-Bytes", "GB", 0.045, 58, 0.35, 0.78, "platform"),
    Usage("AmazonRDS", "InstanceUsage:db.r6g.xlarge", "Hrs", 0.45, 215, 0.18, 0.98, "data"),
    Usage("AmazonRDS", "RDS:GP3-Storage", "GB-Mo", 0.115, 38, 0.30, 1.0, "data"),
    Usage("AmazonS3", "TimedStorage-ByteHrs", "GB-Mo", 0.023, 120, 0.45, 1.0, "data"),
    Usage("AmazonS3", "Requests-Tier1", "Requests", 0.000005, 22, 0.35, 0.80, "data"),
    Usage("AmazonSageMaker", "Host:ml.g5.xlarge", "Hrs", 1.408, 85, 1.10, 0.88, "ml"),
    Usage("AmazonCloudFront", "DataTransfer-Out-Bytes", "GB", 0.085, 84, 0.30, 1.12, "web",
          env_share=PROD_ONLY),
    Usage("AWSLambda", "Lambda-GB-Second", "GB-Second", 0.0000166667, 52, 0.50, 0.75, "checkout"),
    Usage("AmazonDynamoDB", "WriteRequestUnits", "WRU", 0.00000125, 64, 0.32, 0.85, "checkout"),
    Usage("AmazonCloudWatch", "DataProcessing-Bytes", "GB", 0.50, 57, 0.38, 0.84, "platform"),
    Usage("AmazonElastiCache", "NodeUsage:cache.r6g.large", "Hrs", 0.206, 48, 0.10, 1.0, "web"),
]

# (service, usage type, what happened)
INCIDENTS = [
    ("AmazonEC2", "BoxUsage:c6i.2xlarge", "Autoscaling group stuck at maximum size"),
    ("AmazonEC2", "BoxUsage:m6i.xlarge", "Load-test fleet left running"),
    ("AmazonEC2", "NatGateway-Bytes", "Backup job routed through the NAT gateway"),
    ("AmazonS3", "Requests-Tier1", "Retry loop writing small objects"),
    ("AmazonSageMaker", "Host:ml.g5.xlarge", "Idle GPU endpoints not deleted"),
    ("AWSLambda", "Lambda-GB-Second", "Recursive function invocation"),
    ("AmazonDynamoDB", "WriteRequestUnits", "Backfill run against on-demand table"),
    ("AmazonCloudWatch", "DataProcessing-Bytes", "Debug logging enabled in production"),
    ("AmazonRDS", "InstanceUsage:db.r6g.xlarge", "Extra read replicas left after a migration"),
    ("AmazonCloudFront", "DataTransfer-Out-Bytes", "Traffic surge from an uncached download"),
]


def _plan_incidents(rng: np.random.Generator, dates: pd.DatetimeIndex, count: int) -> pd.DataFrame:
    """Pick incidents spread over the period. The last one is always recent."""
    if len(dates) < 14:
        raise ValueError("Generate at least 14 days of data.")
    first = min(60, len(dates) // 3)  # leave some clean history for baselines
    slots = np.linspace(first, max(len(dates) - 20, first), count).astype(int)
    rows = []
    for i, slot in enumerate(slots):
        service, usage_type, cause = INCIDENTS[rng.integers(len(INCIDENTS))]
        start = min(int(slot + rng.integers(0, 12)), len(dates) - 1)
        days = int(rng.integers(1, 7))
        region = rng.choice(list(REGIONS), p=[0.4, 0.25, 0.2, 0.15])
        multiplier = round(float(rng.uniform(1.6, 5.0)), 2)
        if i == count - 1:
            service, usage_type, cause = INCIDENTS[0]
            start, days, region, multiplier = len(dates) - 7, 4, "us-east-1", 3.4
        rows.append(
            {
                "service": service,
                "usage_type": usage_type,
                "region": region,
                "start": dates[start],
                "end": dates[min(start + days - 1, len(dates) - 1)],
                "multiplier": multiplier,
                "cause": cause,
            }
        )
    return pd.DataFrame(rows)


def _persistent_noise(rng: np.random.Generator, n: int, sigma: float, carry: float) -> np.ndarray:
    """Day-to-day noise where part of each day's shock carries over to the next."""
    shocks, noise, level = rng.normal(0, sigma, n), np.empty(n), 0.0
    for t in range(n):
        level = carry * level + shocks[t]
        noise[t] = level
    return noise


def generate(
    start: str = START, end: str = END, seed: int = SEED, incidents: int = 16
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (billing line items in CUR column names, the injected incidents)."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, end, freq="D")
    n = len(dates)
    years = np.arange(n) / 365.25
    is_weekend = dates.day_of_week >= 5
    # Mild yearly cycle, plus a retail-style peak in late November and December.
    season = 1 + 0.03 * np.sin(2 * np.pi * (dates.day_of_year - 80) / 365.25)
    season = season + 0.09 * np.exp(-(((dates.day_of_year - 340) / 16.0) ** 2))
    plan = _plan_incidents(rng, dates, incidents)

    # Demand moves the whole company at once, so it does not average out across services.
    demand = _persistent_noise(rng, n, 0.022, 0.7)

    frames = []
    for u in CATALOG:
        # Releases and clean-ups change a workload's level for good, about once a year.
        steps = np.zeros(n)
        for day in np.flatnonzero(rng.random(n) < 1 / 365):
            steps[day:] += rng.normal(0, 0.10)
        for region, (share, price) in REGIONS.items():
            # Day-to-day noise with some persistence, shared by all environments in a region.
            noise = _persistent_noise(rng, n, 0.035, 0.55) + steps
            if u.term != "Reserved":
                noise = noise + demand
            for env, env_share in zip(ACCOUNTS, u.env_share, strict=True):
                if env_share == 0 or (env != "prod" and region == "ap-south-1"):
                    continue
                weekend = u.weekend if env == "prod" else min(u.weekend, 0.82)
                cost = (
                    u.daily_cost * share * env_share
                    * (1 + u.growth) ** years
                    * np.where(is_weekend, weekend, 1.0)
                    * (season if env == "prod" else 1.0)
                    * np.exp(noise + rng.normal(0, 0.015, n))
                )
                if env == "prod":
                    hit = plan[(plan.usage_type == u.usage_type) & (plan.region == region)]
                    for e in hit.itertuples():
                        cost = np.where((dates >= e.start) & (dates <= e.end),
                                        cost * e.multiplier, cost)
                rate = u.rate * price
                frames.append(
                    pd.DataFrame(
                        {
                            "line_item_usage_start_date": dates,
                            "line_item_usage_account_id": ACCOUNTS[env],
                            "line_item_line_item_type": (
                                "DiscountedUsage" if u.term == "Reserved" else "Usage"
                            ),
                            "line_item_product_code": u.service,
                            "line_item_usage_type": u.usage_type,
                            "product_region_code": region,
                            "pricing_term": u.term,
                            "pricing_unit": u.unit,
                            "line_item_usage_amount": np.round(cost / rate, 4),
                            "line_item_unblended_rate": rate,
                            "line_item_unblended_cost": np.round(cost, 6),
                            "resource_tags_user_environment": env,
                            "resource_tags_user_team": u.team,
                        }
                    )
                )
    items = pd.concat(frames, ignore_index=True)

    # AWS bills the support plan as one fee on the first of the month: 7% of last month's spend.
    monthly = items.groupby(items.line_item_usage_start_date.dt.to_period("M"))[
        "line_item_unblended_cost"
    ].sum()
    firsts = dates[dates.day == 1]
    fees = [round(0.07 * float(monthly.get(d.to_period("M") - 1, monthly.iloc[0])), 2)
            for d in firsts]
    support = pd.DataFrame(
        {
            "line_item_usage_start_date": firsts,
            "line_item_usage_account_id": ACCOUNTS["prod"],
            "line_item_line_item_type": "Fee",
            "line_item_product_code": "AWSSupportBusiness",
            "line_item_usage_type": "SupportPlanFee",
            "product_region_code": "global",
            "pricing_term": "",
            "pricing_unit": "Dollar",
            "line_item_usage_amount": 1.0,
            "line_item_unblended_rate": fees,
            "line_item_unblended_cost": fees,
            "resource_tags_user_environment": "prod",
            "resource_tags_user_team": "platform",
        }
    )
    items = pd.concat([items, support], ignore_index=True)
    items = items.sort_values(["line_item_usage_start_date", "line_item_product_code"],
                              kind="stable", ignore_index=True)
    return items, plan
