"""Command line: generate data, evaluate models, check budgets."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from . import anomaly, budgets, forecasting, generator, ingest
from .store import BillingStore


def _load(path: str | None) -> BillingStore:
    tidy, _ = ingest.read_csv(path) if path else ingest.normalize(generator.generate()[0])
    return BillingStore(tidy)


def cmd_generate(args) -> int:
    items, incidents = generator.generate(args.start, args.end, args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    items.to_csv(out / "billing.csv", index=False)
    incidents.to_csv(out / "injected_incidents.csv", index=False)
    print(f"Wrote {len(items):,} line items and {len(incidents)} incidents to {out}/")
    return 0


def cmd_evaluate(args) -> int:
    """Score forecasts and anomaly detection on several datasets the defaults were not tuned on."""
    scores, detections = [], []
    for seed in range(args.first_seed, args.first_seed + args.seeds):
        items, truth = generator.generate(seed=seed)
        store = BillingStore(ingest.normalize(items)[0])
        s = forecasting.score(forecasting.backtest(store.daily()))
        scores.append(s.assign(seed=seed))
        flags = anomaly.detect(store.daily_by("service", "region"))
        result = anomaly.evaluate(anomaly.group_incidents(flags), truth)
        detections.append({"seed": seed, **result})
    table = pd.concat(scores).groupby("model").mean().drop(columns="seed").sort_values("RMSE")
    print(f"Forecasts: 6 rolling 30-day backtests on each of {args.seeds} datasets\n")
    print(table.round(2).to_string())
    print("\nAnomaly detection against injected incidents\n")
    print(pd.DataFrame(detections).round(2).to_string(index=False))
    return 0


def cmd_check(args) -> int:
    """Exit with 2 when a budget is over or forecast to go over, so a scheduler can alert."""
    store = _load(args.data)
    total, by_service = store.daily(), store.daily_by("service")
    limits = pd.read_csv(args.budgets) if args.budgets else budgets.suggest_budgets(by_service)
    if not {"scope", "monthly_budget"} <= set(limits.columns):
        print("The budgets file needs the columns scope and monthly_budget.", file=sys.stderr)
        return 1
    horizon = forecasting.horizon_to_month_end(total.index[-1], 0)
    ahead = forecasting.predict(total, args.model, horizon)
    status = budgets.check(limits, by_service,
                           forecasting.forecast_services(by_service, args.model, ahead))
    for r in status.itertuples():
        when = f", crosses on {r.crosses_on:%Y-%m-%d}" if pd.notna(r.crosses_on) else ""
        print(f"[{r.status}] {r.scope}: ${r.billed:,.0f} billed, ${r.projected:,.0f} projected "
              f"of ${r.budget:,.0f}{when}")
    return 2 if status["status"].isin([budgets.OVER, budgets.FORECAST_OVER]).any() else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="costengine", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("generate", help="write a synthetic billing CSV")
    p.add_argument("--start", default=generator.START)
    p.add_argument("--end", default=generator.END)
    p.add_argument("--seed", type=int, default=generator.SEED)
    p.add_argument("--out", default="data")
    p.set_defaults(run=cmd_generate)
    p = sub.add_parser("evaluate", help="score the models on fresh synthetic datasets")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--first-seed", type=int, default=100)
    p.set_defaults(run=cmd_evaluate)
    p = sub.add_parser("check-budgets", help="print budget alerts; exit code 2 if any will exceed")
    p.add_argument("--data", help="billing CSV (default: the synthetic demo data)")
    p.add_argument("--budgets", help="CSV with columns scope,monthly_budget")
    p.add_argument("--model", choices=list(forecasting.MODELS), default="XGBoost")
    p.set_defaults(run=cmd_check)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
