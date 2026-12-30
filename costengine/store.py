"""SQLite storage and the SQL behind every breakdown."""

from __future__ import annotations

import sqlite3
import threading

import pandas as pd

from .ingest import COLUMNS, DIMENSIONS

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_items (
    date TEXT NOT NULL,
    service TEXT NOT NULL,
    cost REAL NOT NULL,
    region TEXT NOT NULL,
    account TEXT NOT NULL,
    usage_type TEXT NOT NULL,
    usage_amount REAL NOT NULL,
    pricing_term TEXT NOT NULL,
    environment TEXT NOT NULL,
    team TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_date ON line_items (date, service, region);
"""


class BillingStore:
    """Billing line items in SQLite. Safe to share between Streamlit threads."""

    def __init__(self, items: pd.DataFrame | None = None, path: str = ":memory:"):
        self._con = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._con.executescript(SCHEMA)
        if items is not None:
            self.replace(items)

    def replace(self, items: pd.DataFrame) -> None:
        rows = items[COLUMNS].assign(date=items["date"].dt.strftime("%Y-%m-%d"))
        with self._lock, self._con:
            self._con.execute("DELETE FROM line_items")
            rows.to_sql("line_items", self._con, if_exists="append", index=False)

    def query(self, sql: str, params: tuple | list = ()) -> pd.DataFrame:
        with self._lock:
            return pd.read_sql_query(sql, self._con, params=list(params))

    @staticmethod
    def _where(start=None, end=None, **filters) -> tuple[str, list]:
        clauses, params = [], []
        if start is not None:
            clauses.append("date >= ?")
            params.append(pd.Timestamp(start).strftime("%Y-%m-%d"))
        if end is not None:
            clauses.append("date <= ?")
            params.append(pd.Timestamp(end).strftime("%Y-%m-%d"))
        for column, values in filters.items():
            if column not in DIMENSIONS:
                raise ValueError(f"Unknown dimension: {column}")
            if values:
                clauses.append(f"{column} IN ({', '.join('?' * len(values))})")
                params.extend(values)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def date_range(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        row = self.query("SELECT MIN(date) AS lo, MAX(date) AS hi FROM line_items").iloc[0]
        return pd.Timestamp(row.lo), pd.Timestamp(row.hi)

    def values(self, dimension: str) -> list[str]:
        """Distinct values of a dimension, biggest spend first."""
        if dimension not in DIMENSIONS:
            raise ValueError(f"Unknown dimension: {dimension}")
        return self.query(
            f"SELECT {dimension} AS v FROM line_items GROUP BY {dimension} "
            f"ORDER BY SUM(cost) DESC, {dimension}"
        )["v"].tolist()

    def daily(self, start=None, end=None, **filters) -> pd.Series:
        """Total cost per day, with days that have no charges filled as zero."""
        where, params = self._where(start, end, **filters)
        df = self.query(
            f"SELECT date, SUM(cost) AS cost FROM line_items{where} GROUP BY date ORDER BY date",
            params,
        )
        lo, hi = self.date_range()
        index = pd.date_range(max(lo, pd.Timestamp(start)) if start is not None else lo,
                              min(hi, pd.Timestamp(end)) if end is not None else hi, freq="D")
        series = pd.Series(df["cost"].to_numpy(), index=pd.to_datetime(df["date"]), dtype=float)
        return series.reindex(index, fill_value=0.0).rename("cost")

    def daily_by(self, *dimensions: str, start=None, end=None, **filters) -> pd.DataFrame:
        """Cost per day and dimension, one column per value (or tuple of values)."""
        for d in dimensions:
            if d not in DIMENSIONS:
                raise ValueError(f"Unknown dimension: {d}")
        where, params = self._where(start, end, **filters)
        cols = ", ".join(dimensions)
        df = self.query(
            f"SELECT date, {cols}, SUM(cost) AS cost FROM line_items{where} "
            f"GROUP BY date, {cols}", params,
        )
        df["date"] = pd.to_datetime(df["date"])
        wide = df.pivot(index="date", columns=list(dimensions), values="cost")
        if len(dimensions) == 1:
            wide.columns = wide.columns.get_level_values(0)
        lo, hi = self.date_range()
        index = pd.date_range(max(lo, pd.Timestamp(start)) if start is not None else lo,
                              min(hi, pd.Timestamp(end)) if end is not None else hi, freq="D")
        return wide.reindex(index).fillna(0.0)

    def totals(self, dimension: str, start=None, end=None, **filters) -> pd.Series:
        """Total cost per value of a dimension, biggest first."""
        if dimension not in DIMENSIONS:
            raise ValueError(f"Unknown dimension: {dimension}")
        where, params = self._where(start, end, **filters)
        df = self.query(
            f"SELECT {dimension} AS k, SUM(cost) AS cost FROM line_items{where} "
            f"GROUP BY {dimension} ORDER BY cost DESC", params,
        )
        return pd.Series(df["cost"].to_numpy(), index=df["k"], name="cost", dtype=float)
