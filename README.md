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
aws_lab/           temporary EC2 and S3 test runs with cleanup
views/             one file per dashboard page
ui.py              shared state, caching and chart styling
streamlit_app.py   entry point
tests/             engine and dashboard tests
```

## Deploy on Streamlit Community Cloud

1. Sign in at [share.streamlit.io](https://share.streamlit.io) and choose **Create app**.
2. Pick this repository, the `main` branch and `streamlit_app.py`.
3. Deploy. No secrets are needed.

## Tested on AWS

The live app runs on Streamlit. On 30 December 2026 I also deployed it to AWS for a short test on
the Free plan, then deleted everything.

| Test | Result |
|---|---|
| **EC2** | The full dashboard ran on one `t3.small` server in `us-east-2` for 21 minutes. It was ready in 2.5 minutes, and all 40 tests passed on the server |
| **S3** | The synthetic dataset went to a private bucket through a user limited to one folder. The download matched, and other access was refused |
| **Cleanup** | The scripts confirmed that no server, disk, firewall, network, bucket or user was left |
| **Estimated EC2 credits** | $0.009, and at most $0.037 |
| **Actual credits** | Pending. AWS takes about a day to report usage |

![The server running in the EC2 console](docs/aws/ec2-running.png)

Every page of the dashboard while it ran on that server. The address is hidden. Select a picture to
enlarge it.

<table>
<tr>
<td width="50%"><b>Overview</b><br><a href="docs/aws/app-overview.png"><img src="docs/aws/app-overview.png" alt="Overview page running on EC2"></a></td>
<td width="50%"><b>Forecast</b><br><a href="docs/aws/app-forecast.png"><img src="docs/aws/app-forecast.png" alt="Forecast page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Anomalies</b><br><a href="docs/aws/app-anomalies.png"><img src="docs/aws/app-anomalies.png" alt="Anomalies page running on EC2"></a></td>
<td width="50%"><b>Budgets</b><br><a href="docs/aws/app-budgets.png"><img src="docs/aws/app-budgets.png" alt="Budgets page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Savings</b><br><a href="docs/aws/app-savings.png"><img src="docs/aws/app-savings.png" alt="Savings page running on EC2"></a></td>
<td width="50%"><b>What-if</b><br><a href="docs/aws/app-what-if.png"><img src="docs/aws/app-what-if.png" alt="What-if page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Data</b><br><a href="docs/aws/app-data.png"><img src="docs/aws/app-data.png" alt="Data page running on EC2"></a></td>
</tr>
</table>

Only my own IP address could open the server, it had no SSH access, and it was set to delete itself
after two hours.

To repeat it, use an AWS account on the Free plan, open **CloudShell** in the AWS console and run:

```bash
git clone https://github.com/GauthamiNP/cloud-cost-forecasting-engine.git
cd cloud-cost-forecasting-engine/aws_lab
python3 ec2_demo.py start      # shows the cost and waits for yes
python3 ec2_demo.py finish     # deletes everything and prints a report
```

[The AWS guide](docs/aws.md) has the full steps, the S3 test, more screenshots and cost details.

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
