"""Rule-based savings ideas, sized from the last 30 days of billing data.

Every rule states the saving it assumes. They are estimates to prioritise work, not quotes.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from .store import BillingStore

WINDOW = 30
SAVINGS_PLAN_DISCOUNT = 0.27
GP3_DISCOUNT = 0.20
OFF_HOURS_SHARE = 0.60  # working hours (weekdays 08:00-20:00) are 60 of 168, so 64% is idle time
NAT_AVOIDABLE = 0.50
S3_COLD_SHARE, S3_COLD_DISCOUNT = 0.50, 0.45
LOGS_AVOIDABLE = 0.30
MIN_MONTHLY_SAVING = 20.0

# ElastiCache is left out because its nodes cannot be stopped.
INSTANCE_USAGE = ("BoxUsage", "InstanceUsage:db", "Host:ml")


def recommendations(store: BillingStore) -> pd.DataFrame:
    _, last = store.date_range()
    start = last - pd.Timedelta(days=WINDOW - 1)
    items = store.query(
        "SELECT date, service, usage_type, pricing_term, environment, SUM(cost) AS cost "
        "FROM line_items WHERE date >= ? GROUP BY date, service, usage_type, pricing_term, "
        "environment", (start.strftime("%Y-%m-%d"),),
    )
    kind = items["usage_type"].str
    nonprod = items["environment"].str.lower().isin(["dev", "development", "staging", "test", "qa"])
    rows: list[dict] = []

    def add(title: str, service: str, spend: float, share: float, effort: str, why: str) -> None:
        if spend * share >= MIN_MONTHLY_SAVING:
            rows.append({"title": title, "service": service, "monthly_spend": spend,
                         "monthly_saving": spend * share, "effort": effort, "why": why})

    def cost(mask) -> float:
        return float(items.loc[mask, "cost"].sum()) * 30 / WINDOW

    rules: list[Callable[[], None]] = []

    @rules.append
    def savings_plan() -> None:
        # Only the level that is always running is safe to commit to, so use a low day.
        mask = kind.contains("BoxUsage") & (items["pricing_term"] == "OnDemand") & ~nonprod
        daily = items[mask].groupby("date")["cost"].sum()
        if len(daily) >= 14:
            steady = float(daily.quantile(0.10)) * 30
            add("Cover steady production compute with a Savings Plan", "AmazonEC2", steady,
                SAVINGS_PLAN_DISCOUNT, "Low",
                f"About ${steady:,.0f} a month of on-demand compute never switches off. "
                f"Assumes a {SAVINGS_PLAN_DISCOUNT:.0%} discount for a one-year commitment.")

    @rules.append
    def schedules() -> None:
        for service, group in items[nonprod & kind.startswith(INSTANCE_USAGE)].groupby("service"):
            spend = float(group["cost"].sum()) * 30 / WINDOW
            add("Switch off non-production instances at night and on weekends", service, spend,
                OFF_HOURS_SHARE, "Medium",
                f"Dev and staging cost ${spend:,.0f} a month and run around the clock. Assumes "
                f"{OFF_HOURS_SHARE:.0%} of hours can be switched off.")

    @rules.append
    def gp3() -> None:
        add("Move EBS volumes from gp2 to gp3", "AmazonEC2", cost(kind.contains("gp2")),
            GP3_DISCOUNT, "Low",
            f"gp3 storage costs {GP3_DISCOUNT:.0%} less per GB, and volumes can be changed "
            "while attached.")

    @rules.append
    def nat() -> None:
        add("Send S3 and DynamoDB traffic through gateway endpoints", "AmazonEC2",
            cost(kind.contains("NatGateway-Bytes")), NAT_AVOIDABLE, "Low",
            "Gateway endpoints for S3 and DynamoDB are free, while NAT charges per GB. Assumes "
            f"{NAT_AVOIDABLE:.0%} of the traffic goes to those services.")

    @rules.append
    def s3_tiering() -> None:
        add("Move cold S3 objects to cheaper storage", "AmazonS3",
            cost(kind.contains("TimedStorage-ByteHrs")), S3_COLD_SHARE * S3_COLD_DISCOUNT, "Medium",
            f"Assumes {S3_COLD_SHARE:.0%} of data is rarely read and costs "
            f"{S3_COLD_DISCOUNT:.0%} less in an infrequent-access tier.")

    @rules.append
    def logs() -> None:
        add("Cut log volume sent to CloudWatch", "AmazonCloudWatch",
            cost((items["service"] == "AmazonCloudWatch") & kind.contains("DataProcessing")),
            LOGS_AVOIDABLE, "Medium",
            f"Assumes {LOGS_AVOIDABLE:.0%} of ingested logs are debug or duplicate lines that "
            "can be dropped or sampled.")

    for rule in rules:
        rule()
    columns = ["title", "service", "monthly_spend", "monthly_saving", "effort", "why"]
    return pd.DataFrame(rows, columns=columns).sort_values(
        "monthly_saving", ascending=False, ignore_index=True)
