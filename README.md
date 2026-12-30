# Cloud Cost Forecasting Engine

Forecast AWS spend, catch unusual costs and see budget overruns before they happen.

**[Open the live app](https://cloud-cost-forecasting-engine.streamlit.app)**

The app reads an AWS-style billing export, predicts daily and monthly cost, flags anomalies, checks
budgets against the forecast, suggests savings and lets you test what-if scenarios. It ships with
two years of synthetic billing data, so it runs without an AWS account.

![Overview page](docs/overview.png)

## What it does

| Page | What you get |
|---|---|
| Overview | Spend by service, region, environment and time |
| Forecast | Daily and monthly forecasts with an 80% range, and a comparison of every model |
| Anomalies | Unusual days grouped into incidents, with the usage type behind each one |
| Budgets | Alerts for budgets that are over, or forecast to go over, with the date |
| Savings | Ideas sized from the last 30 days, each with its assumption stated |
| What-if | The forecast under traffic changes, savings ideas or a new workload |
| Data | Upload your own Cost and Usage Report (CSV or CSV.GZ) |

![Forecast page](docs/forecast.png)

## Run it

Needs Python 3.11 or newer.

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

The same engine works from the command line:

```bash
python -m costengine generate                    # write the synthetic billing CSV to data/
python -m costengine evaluate                    # score the models on fresh datasets
python -m costengine check-budgets --data billing.csv --budgets budgets.csv
```

`check-budgets` exits with code 2 when a budget is over or forecast to go over, so a scheduled job
can send the alert.

## Results

Scores on five synthetic datasets that were not used to set the defaults. Run
`python -m costengine evaluate` to reproduce them.

**Forecasting.** Six rolling 30-day backtests per dataset. Each model sees only the past. Average
daily spend in the tested period is about $2,500.

| Model | MAE | RMSE | MAPE | 30-day total error |
|---|---|---|---|---|
| Prophet | $79.72 | $104.44 | 3.3% | 1.6% |
| ARIMA | $79.65 | $106.26 | 3.2% | 1.6% |
| XGBoost | $82.46 | $109.42 | 3.4% | 1.7% |
| Seasonal naive (baseline) | $87.54 | $117.74 | 3.5% | 2.3% |

The three models are close to each other and beat the baseline by 7% to 11% on RMSE. The app picks
the one with the lowest RMSE on the data it has loaded.

**Anomaly detection.** At medium sensitivity the detector finds 75% to 88% of the planted incidents,
and 92% to 100% of what it flags is a real incident. Most misses are small increases in one region
of a large service.

These numbers describe synthetic data. Real bills are messier, so expect lower accuracy.

## How it works

1. **Ingest.** CUR column names (both the Athena and the older CSV style) are mapped to one schema
   and loaded into SQLite. Every breakdown is a SQL query.
2. **Prepare.** Fees billed on the 1st of the month are forecast separately, and one-off spikes are
   smoothed so that models do not repeat them.
3. **Forecast.** ARIMA, Prophet and XGBoost are compared with a seasonal baseline. XGBoost learns
   ratios to the recent level, because trees cannot extend a trend.
4. **Range.** The 80% range comes from how wrong the chosen model was in the backtests at each
   distance.
5. **Detect.** Each service and region is compared with its own past weeks. An Isolation Forest
   scores the deviations, and a day is flagged only if it is also well above normal in dollars.

```
costengine/        engine: generator, ingest, store, forecasting, anomaly, budgets, recommend, simulate
views/             one file per dashboard page
ui.py              shared state, caching and chart styling
streamlit_app.py   entry point
tests/             engine and dashboard tests
```

## Deploy on Streamlit Community Cloud

1. Sign in at [share.streamlit.io](https://share.streamlit.io) and choose **Create app**.
2. Pick this repository, the `main` branch and `streamlit_app.py`.
3. Deploy. No secrets are needed.

## Tests

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

## Next steps

- Pull data from the AWS Cost Explorer API
- Support Azure and Google Cloud billing exports
- Send budget alerts by email or Slack

All billing data in this repository is synthetic. Prices approximate public AWS on-demand rates.
