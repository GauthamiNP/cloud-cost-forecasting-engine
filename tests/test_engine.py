import io

import numpy as np
import pandas as pd
import pytest

from costengine import anomaly, budgets, forecasting, generator, ingest, recommend, simulate
from costengine.__main__ import main
from costengine.store import BillingStore


def days(n, start="2026-01-01"):
    return pd.date_range(start, periods=n, freq="D")


# --- Data ---


def test_generator_is_reproducible_and_consistent(demo):
    items, incidents = demo
    again, _ = generator.generate()
    pd.testing.assert_frame_equal(items, again)
    product = items["line_item_usage_amount"] * items["line_item_unblended_rate"]
    assert np.allclose(product, items["line_item_unblended_cost"], atol=0.01, rtol=1e-3)
    assert len(incidents) == 16


def test_store_totals_match_the_bill(demo, store):
    bill = demo[0]["line_item_unblended_cost"].sum()
    assert store.daily().sum() == pytest.approx(bill)
    assert store.daily_by("service", "region").to_numpy().sum() == pytest.approx(bill)
    assert store.totals("region").sum() == pytest.approx(bill)


def test_store_filters_and_rejects_unknown_columns(store):
    one = store.daily(start="2026-01-01", end="2026-01-31", service=["AmazonS3"])
    assert len(one) == 31
    assert one.sum() == pytest.approx(
        store.totals("service", start="2026-01-01", end="2026-01-31")["AmazonS3"])
    with pytest.raises(ValueError):
        store.totals("cost; DROP TABLE line_items")
    with pytest.raises(ValueError):
        store.daily(bogus=["x"])


def test_legacy_columns_hourly_rows_credits_and_bad_rows():
    csv = io.StringIO(
        "lineItem/UsageStartDate,lineItem/ProductCode,lineItem/UnblendedCost,product/region\n"
        "2026-01-01T00:00:00Z,AmazonEC2,1.5,us-east-1\n"
        "2026-01-01T23:00:00Z,AmazonEC2,2.5,us-east-1\n"
        "2026-01-03T00:00:00Z,AmazonEC2,-1.0,us-east-1\n"
        "not a date,AmazonEC2,9,us-east-1\n"
        "2026-01-03T00:00:00Z,,9,us-east-1\n"
    )
    tidy, report = ingest.read_csv(csv)
    assert report.rows_dropped == 2
    assert "environment" in report.missing_optional
    assert BillingStore(tidy).daily().tolist() == [4.0, 0.0, -1.0]


@pytest.mark.parametrize("text", ["a,b\n1,2\n", "", "date,service,cost\nx,y,z\n"])
def test_unusable_files_give_a_clear_error(text):
    with pytest.raises(ingest.IngestError):
        ingest.read_csv(io.StringIO(text))


# --- Forecasting ---


@pytest.mark.parametrize("model", list(forecasting.MODELS))
def test_models_follow_a_weekly_pattern_and_monthly_fee(model):
    index = days(300)
    y = pd.Series(np.where(index.day_of_week >= 5, 60.0, 100.0), index=index)
    y = y * (1 + 0.01 * np.random.default_rng(0).standard_normal(300))
    y[index.day == 1] += 500
    p = forecasting.predict(y, model, 45)
    assert p.index[0] == index[-1] + pd.Timedelta(days=1)
    expected = np.where(p.index.day_of_week >= 5, 60.0, 100.0) + np.where(p.index.day == 1, 500, 0)
    assert np.abs(p - expected).max() < 25
    assert np.abs(p - expected).mean() < 6


def test_backtest_never_trains_on_the_future(monkeypatch):
    seen = []

    def spy(y, horizon):
        seen.append(y.index[-1])
        return np.full(horizon, y.mean())

    monkeypatch.setitem(forecasting.MODELS, "spy", spy)
    y = pd.Series(np.random.default_rng(1).uniform(90, 110, 200), index=days(200))
    r = forecasting.backtest(y, ["spy"], folds=3)
    assert (r.groupby("fold")["date"].min().to_numpy() > np.array(seen)).all()
    assert r["fold"].nunique() == 3


def test_score_uses_standard_formulas():
    r = pd.DataFrame({"model": "m", "fold": 1, "step": [1, 2], "actual": [10.0, 20.0],
                      "predicted": [13.0, 16.0]})
    s = forecasting.score(r).iloc[0]
    assert s["MAE"] == pytest.approx(3.5)
    assert s["RMSE"] == pytest.approx(np.sqrt(12.5))


def test_models_beat_the_baseline_on_demo_data(store):
    s = forecasting.score(forecasting.backtest(store.daily())).set_index("model")["RMSE"]
    assert s.drop(forecasting.BASELINE).min() < s[forecasting.BASELINE]


def test_short_new_and_stopped_services():
    with pytest.raises(ValueError):
        forecasting.backtest(pd.Series(1.0, index=days(60)))
    y = pd.Series(0.0, index=days(200))
    assert (forecasting.predict(y, "XGBoost", 10) == 0).all()
    y.iloc[-40:] = 50.0
    assert forecasting.predict(y, "ARIMA", 10).to_numpy() == pytest.approx(50.0)
    y.iloc[:], y.iloc[:100] = 0.0, 50.0
    assert (forecasting.predict(y, "Prophet", 10) == 0).all()


def test_service_forecasts_add_up_and_ranges_contain_the_forecast(store):
    y = store.daily()
    r = forecasting.backtest(y, ["XGBoost"])
    p = forecasting.predict(y, "XGBoost", 43)
    ranged = forecasting.add_range(p, r, "XGBoost")
    assert (ranged["low"] <= ranged["forecast"]).all()
    assert (ranged["forecast"] <= ranged["high"]).all()
    parts = forecasting.forecast_services(store.daily_by("service"), "XGBoost", p)
    assert parts.sum(axis=1).to_numpy() == pytest.approx(p.to_numpy())


@pytest.mark.parametrize("last,months,expected", [
    ("2026-11-18", 0, 12), ("2026-11-18", 1, 43), ("2026-11-30", 0, 31), ("2026-01-31", 1, 59),
])
def test_horizon_to_month_end(last, months, expected):
    assert forecasting.horizon_to_month_end(pd.Timestamp(last), months) == expected


# --- Anomalies ---


def test_detector_on_unseen_data():
    items, truth = generator.generate(seed=100)
    s = BillingStore(ingest.normalize(items)[0])
    found = anomaly.group_incidents(anomaly.detect(s.daily_by("service", "region")))
    result = anomaly.evaluate(found, truth)
    assert result["recall"] >= 0.7
    assert result["precision"] >= 0.8


def test_detector_handles_short_history(store):
    wide = store.daily_by("service", "region", start="2026-10-20")
    assert anomaly.group_incidents(anomaly.detect(wide)).empty


# --- Budgets, savings, scenarios ---


def test_budget_statuses():
    actual = pd.DataFrame({"A": 10.0, "B": 10.0, "C": 10.0}, index=days(10, "2026-06-01"))
    ahead = pd.DataFrame({"A": 10.0, "B": 10.0, "C": 10.0}, index=days(20, "2026-06-11"))
    limits = pd.DataFrame({"scope": ["A", "B", "C", "Total", "gone"],
                           "monthly_budget": [90, 205, 1000, 905, 5]})
    s = budgets.check(limits, actual, ahead).set_index("scope")
    assert s["status"].to_dict() == {
        "A": budgets.OVER, "B": budgets.FORECAST_OVER, "C": budgets.OK, "Total": budgets.WATCH}
    assert s.loc["B", "crosses_on"] == pd.Timestamp("2026-06-21")
    assert s.index[0] == "A"


def test_savings_never_exceed_spend(store):
    ideas = recommend.recommendations(store)
    assert len(ideas) >= 5
    assert (ideas["monthly_saving"] < ideas["monthly_spend"]).all()
    spend = store.daily_by("service").tail(30).sum()
    saved = ideas.groupby("service")["monthly_saving"].sum()
    assert (saved < spend[saved.index]).all()


def test_simulation():
    base = pd.DataFrame({"A": 100.0, "Fee": 50.0}, index=days(10))
    scenario = simulate.Scenario(base.index[5], traffic=0.2, usage={"A": 0.5}, price={"A": 0.1},
                                 new_daily_cost=7)
    out = simulate.simulate(base, scenario, fixed=("Fee",))
    assert out["A"].iloc[4] == 100
    assert out["A"].iloc[5] == pytest.approx(100 * 1.2 * 1.5 * 0.9)
    assert (out["Fee"] == 50).all()
    assert out["New workload"].sum() == 35
    pd.testing.assert_frame_equal(
        simulate.simulate(base, simulate.Scenario(base.index[0])), base)


def test_cli_exit_codes(tmp_path, capsys):
    main(["generate", "--start", "2026-01-01", "--end", "2026-07-15", "--out", str(tmp_path)])
    data = str(tmp_path / "billing.csv")
    limits = tmp_path / "budgets.csv"
    limits.write_text("scope,monthly_budget\nTotal,10\n")
    assert main(["check-budgets", "--data", data, "--budgets", str(limits)]) == 2
    limits.write_text("scope,monthly_budget\nTotal,10000000\n")
    assert main(["check-budgets", "--data", data, "--budgets", str(limits)]) == 0
    assert "On track" in capsys.readouterr().out
