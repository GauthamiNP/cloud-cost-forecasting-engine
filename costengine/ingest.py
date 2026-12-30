"""Read AWS billing exports into one tidy schema."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

# Tidy column -> accepted names: CUR 2.0 / Athena style first, then the legacy CSV style.
ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("line_item_usage_start_date", "lineItem/UsageStartDate", "date"),
    "service": ("line_item_product_code", "lineItem/ProductCode", "service"),
    "cost": ("line_item_unblended_cost", "lineItem/UnblendedCost", "cost"),
    "region": ("product_region_code", "product_region", "product/regionCode", "product/region",
               "region"),
    "account": ("line_item_usage_account_id", "lineItem/UsageAccountId", "account"),
    "usage_type": ("line_item_usage_type", "lineItem/UsageType", "usage_type"),
    "usage_amount": ("line_item_usage_amount", "lineItem/UsageAmount", "usage_amount"),
    "pricing_term": ("pricing_term", "pricing/term"),
    "environment": ("resource_tags_user_environment", "resourceTags/user:Environment",
                    "resourceTags/user:environment", "environment"),
    "team": ("resource_tags_user_team", "resourceTags/user:Team", "resourceTags/user:team",
             "team"),
}
REQUIRED = ("date", "service", "cost")
COLUMNS = list(ALIASES)
DIMENSIONS = ["service", "region", "account", "usage_type", "pricing_term", "environment", "team"]


class IngestError(ValueError):
    """The file cannot be read as a billing export."""


@dataclass
class IngestReport:
    rows_read: int
    rows_kept: int
    missing_optional: list[str] = field(default_factory=list)

    @property
    def rows_dropped(self) -> int:
        return self.rows_read - self.rows_kept


def normalize(raw: pd.DataFrame) -> tuple[pd.DataFrame, IngestReport]:
    """Map known column names to the tidy schema and aggregate to one row per day and dimension.

    Credits, refunds and fees are kept, so totals match the unblended cost on the bill.
    """
    lookup = {str(c).strip().lower(): c for c in raw.columns}
    found: dict[str, str] = {}
    for target, names in ALIASES.items():
        for name in names:
            if name.lower() in lookup:
                found[target] = lookup[name.lower()]
                break
    missing = [c for c in REQUIRED if c not in found]
    if missing:
        expected = "; ".join(f"{c} (for example {ALIASES[c][0]})" for c in missing)
        raise IngestError(f"Missing required columns: {expected}")

    df = pd.DataFrame(index=raw.index)
    df["date"] = pd.to_datetime(
        raw[found["date"]], errors="coerce", utc=True, format="mixed"
    ).dt.tz_localize(None).dt.normalize()
    df["cost"] = pd.to_numeric(raw[found["cost"]], errors="coerce")
    df["usage_amount"] = (
        pd.to_numeric(raw[found["usage_amount"]], errors="coerce").fillna(0.0)
        if "usage_amount" in found else 0.0
    )
    for col in DIMENSIONS:
        if col in found:
            text = raw[found[col]].astype("string").str.strip()
            df[col] = text.where(text.notna() & (text != ""), "unknown").astype(str)
        else:
            df[col] = "unknown"

    good = df["date"].notna() & df["cost"].notna() & (df["service"] != "unknown")
    kept = df[good]
    if kept.empty:
        raise IngestError("No usable rows: every row lacks a valid date, service or cost.")
    tidy = kept.groupby(["date", *DIMENSIONS], as_index=False)[["cost", "usage_amount"]].sum()
    report = IngestReport(
        rows_read=len(raw),
        rows_kept=int(good.sum()),
        missing_optional=[c for c in COLUMNS if c not in found],
    )
    return tidy[COLUMNS], report


def read_csv(source) -> tuple[pd.DataFrame, IngestReport]:
    """Read a CSV path or file object. Gzip is handled when the name ends in .gz."""
    name = str(getattr(source, "name", source))
    try:
        raw = pd.read_csv(source, dtype="string",
                          compression="gzip" if name.endswith(".gz") else None)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError, OSError) as exc:
        raise IngestError(f"Could not read the file as CSV: {exc}") from exc
    return normalize(raw)
