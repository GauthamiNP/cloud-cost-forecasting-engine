# Running the project on AWS

The public demo stays on [Streamlit](https://cloud-cost-forecasting-engine.streamlit.app). These two
scripts are for short, temporary test runs on AWS. Both delete everything they create.

| Script | What it does |
|---|---|
| [`aws_lab/ec2_demo.py`](../aws_lab/ec2_demo.py) | Runs the dashboard on one EC2 server for up to two hours |
| [`aws_lab/s3_lab.py`](../aws_lab/s3_lab.py) | Uploads the synthetic dataset to a private S3 bucket and checks who can read it |

## What was tested

Both runs took place on 30 December 2026 in `us-east-2`, on an AWS Free plan account.

### EC2

| | |
|---|---|
| Server | `t3.small`, Amazon Linux 2023, Python 3.13 |
| App version | `5bec32a` |
| Time from launch to ready | 2.5 minutes |
| Tests on the server | 40 passed in 39.89 seconds |
| Time running | 20.9 minutes |
| Estimated credits | $0.009, and at most $0.037 |
| Actual credits | Pending. The balance still read $100.00 right after the run, but AWS takes about a day to report usage |
| Left after cleanup | No servers, disks, firewalls, gateways, subnets or networks |

IP addresses, resource IDs and account details are hidden in these screenshots.

![Install, tests and app start](aws/server-tests.png)
![The server in the EC2 console](aws/ec2-running.png)
![Cleanup report](aws/cleanup-report.png)

All seven dashboard pages, served from EC2:

<table>
<tr>
<td width="50%"><b>Overview</b><br><a href="aws/app-overview.png"><img src="aws/app-overview.png" alt="Overview page running on EC2"></a></td>
<td width="50%"><b>Forecast</b><br><a href="aws/app-forecast.png"><img src="aws/app-forecast.png" alt="Forecast page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Anomalies</b><br><a href="aws/app-anomalies.png"><img src="aws/app-anomalies.png" alt="Anomalies page running on EC2"></a></td>
<td width="50%"><b>Budgets</b><br><a href="aws/app-budgets.png"><img src="aws/app-budgets.png" alt="Budgets page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Savings</b><br><a href="aws/app-savings.png"><img src="aws/app-savings.png" alt="Savings page running on EC2"></a></td>
<td width="50%"><b>What-if</b><br><a href="aws/app-what-if.png"><img src="aws/app-what-if.png" alt="What-if page running on EC2"></a></td>
</tr>
<tr>
<td width="50%"><b>Data</b><br><a href="aws/app-data.png"><img src="aws/app-data.png" alt="Data page running on EC2"></a></td>
</tr>
</table>

### S3

| Check | Result |
|---|---|
| Limited user can upload, and the download matches | Passed |
| Limited user cannot write to other folders, delete files or list buckets | Passed |
| The public cannot read the file | Passed |
| Bucket, file, user and access key deleted | Passed |
| Estimated credits | $0.000056 for 13 counted requests |

The dataset is synthetic. These AWS usage figures are real and are not used to train any model.

## Run it yourself

1. Create an account at [aws.amazon.com/free](https://aws.amazon.com/free/) and choose the **Free**
   plan. It is for people who have never had an AWS account.
2. In the AWS console, open **CloudShell**, a terminal in the browser. It needs no access keys.
3. Get the scripts:

   ```bash
   git clone https://github.com/GauthamiNP/cloud-cost-forecasting-engine.git
   cd cloud-cost-forecasting-engine/aws_lab
   ```

**EC2**

```bash
python3 ec2_demo.py start      # asks for your IP address, shows the cost, then waits for yes
python3 ec2_demo.py finish     # deletes everything and prints a report
python3 ec2_demo.py credits    # run a day later to see the credits used
```

If the app does not open, your address may have changed. Allow it with
`python3 ec2_demo.py allow <your IP>`.

**S3**

```bash
python3 s3_lab.py run          # upload, check and delete
python3 s3_lab.py cleanup      # only needed if a run was interrupted
```

## How the EC2 run is kept safe and cheap

- It starts only if AWS confirms the Free plan and lists the server size as Free Tier eligible.
- It creates its own network, so nothing else in the account is touched.
- The firewall allows only your IP address and the CloudShell session. There is no SSH access.
- The server terminates itself after two hours, and its disk goes with it. `finish` removes the
  network parts, which cost nothing.
- If the install fails, everything is deleted straight away.

The [Free plan](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)
uses credits instead of charging you, and ends after six months or when they run out. Avoid
**Upgrade plan**, AWS Organizations and Control Tower, because each one moves the account to a paid
plan.

## Limits of this test

- It was one short run with one visitor, not a production setup or a load test.
- The page was served over plain HTTP, without a domain or certificate.
- Terraform was not used. The scripts call AWS directly and clean up after themselves.
