"""Short S3 practice run: private bucket, scoped permissions, download check, full cleanup.

Made for AWS CloudShell, which already has Python and boto3 and needs no access keys:

    python3 s3_lab.py run       # do everything, then delete everything
    python3 s3_lab.py cleanup   # delete anything an interrupted run left behind

Only the synthetic dataset is uploaded. The report holds no account ID, bucket name or keys.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

PREFIX = "cost-lab-"
TAG = {"Key": "Project", "Value": "cloud-cost-forecasting-lab"}
POLICY = "lab-scope"
DATASET = Path(__file__).resolve().parent / "synthetic_daily_costs.csv"
KEY = "synthetic/daily_costs.csv"
# Approximate S3 Standard rates in dollars (US East). Used for the estimate only.
WRITE_RATE, READ_RATE, GB_MONTH = 0.005 / 1000, 0.0004 / 1000, 0.023
FREE_REQUESTS = ("Delete", "Abort")


def region() -> str:
    """The Region of this account. CloudShell sets it, and some accounts cannot change it."""
    name = boto3.session.Session().region_name
    if not name:
        raise SystemExit("No AWS Region is set. Run this in CloudShell, or set AWS_DEFAULT_REGION.")
    return name


def create_bucket(s3, bucket: str) -> None:
    where = s3.meta.region_name
    extra = {} if where == "us-east-1" else {
        "CreateBucketConfiguration": {"LocationConstraint": where}}
    s3.create_bucket(Bucket=bucket, **extra)


def code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


def count_calls(client, counter: Counter) -> None:
    client.meta.events.register(
        "before-call.s3", lambda model, **_: counter.update([model.name]))


def plan() -> dict:
    """Account plan and remaining credits, or empty when the API is not available."""
    try:
        state = boto3.client("freetier", region_name="us-east-1").get_account_plan_state()
    except (ClientError, BotoCoreError, AttributeError):
        return {}
    credits = state.get("accountPlanRemainingCredits") or {}
    return {"plan": state.get("accountPlanType", "unknown"), "credits_left": credits.get("amount")}


def denied(call, *args, **kwargs) -> bool:
    """True only when AWS itself refuses the call for lack of permission."""
    try:
        call(*args, **kwargs)
    except ClientError as error:
        return code(error) in ("AccessDenied", "403")
    return False


def scoped_policy(bucket: str) -> str:
    """Read and write one folder of one bucket. No deletes, nothing else in the account."""
    return json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"],
         "Resource": f"arn:aws:s3:::{bucket}/synthetic/*"},
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{bucket}",
         "Condition": {"StringLike": {"s3:prefix": "synthetic/*"}}},
    ]})


def upload_when_ready(s3, bucket: str, body: bytes, wait: float) -> None:
    """New access keys take a few seconds to work everywhere, so retry the first upload."""
    for attempt in range(12):
        try:
            s3.put_object(Bucket=bucket, Key=KEY, Body=body, ContentType="text/csv")
            return
        except ClientError as error:
            if code(error) not in ("InvalidAccessKeyId", "AccessDenied") or attempt == 11:
                raise
            time.sleep(wait)


def delete_bucket(s3, bucket: str) -> None:
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            s3.delete_object(Bucket=bucket, Key=item["Key"])
    s3.delete_bucket(Bucket=bucket)


def delete_user(iam, user: str) -> None:
    for key in iam.list_access_keys(UserName=user)["AccessKeyMetadata"]:
        iam.delete_access_key(UserName=user, AccessKeyId=key["AccessKeyId"])
    for name in iam.list_user_policies(UserName=user)["PolicyNames"]:
        iam.delete_user_policy(UserName=user, PolicyName=name)
    iam.delete_user(UserName=user)


def leftovers(s3, iam, own: str = "") -> tuple[list[str], list[str]]:
    """Lab buckets and users that still exist: this run's own, or matching both name and tag."""
    buckets = []
    for b in s3.list_buckets()["Buckets"]:
        if b["Name"] == own:
            buckets.append(own)
        elif b["Name"].startswith(PREFIX):
            try:
                tags = s3.get_bucket_tagging(Bucket=b["Name"])["TagSet"]
            except ClientError:
                continue
            if TAG in tags:
                buckets.append(b["Name"])
    users = []
    for page in iam.get_paginator("list_users").paginate():
        for u in page["Users"]:
            if (u["UserName"].startswith(PREFIX)
                    and TAG in iam.list_user_tags(UserName=u["UserName"])["Tags"]):
                users.append(u["UserName"])
    return buckets, users


def cleanup(s3, iam, own: str = "") -> bool:
    """Delete every lab resource and confirm that none is left."""
    buckets, users = leftovers(s3, iam, own)
    for remove, client, names in ((delete_bucket, s3, buckets), (delete_user, iam, users)):
        for name in names:
            try:
                remove(client, name)
            except ClientError as error:
                print(f"Could not delete {name}: {code(error)}", file=sys.stderr)
    return leftovers(s3, iam, own) == ([], [])


def run(dataset: Path = DATASET, wait: float = 5.0) -> dict:
    body = dataset.read_bytes()
    calls: Counter = Counter()
    home = region()
    s3 = boto3.client("s3", region_name=home)
    iam = boto3.client("iam")
    count_calls(s3, calls)
    name = PREFIX + secrets.token_hex(8)
    checks: dict[str, bool] = {}
    report = {
        "data_uploaded": "synthetic",
        "run_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),  # noqa: UP017
        "region": home, "file_bytes": len(body), "plan_before": plan(), "checks": checks,
    }
    started = time.time()
    try:
        create_bucket(s3, name)
        s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [TAG]})
        s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True,
            "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
        iam.create_user(UserName=name, Tags=[TAG])
        iam.put_user_policy(UserName=name, PolicyName=POLICY, PolicyDocument=scoped_policy(name))
        key = iam.create_access_key(UserName=name)["AccessKey"]
        scoped = boto3.client("s3", region_name=home, aws_access_key_id=key["AccessKeyId"],
                              aws_secret_access_key=key["SecretAccessKey"], aws_session_token=None)
        count_calls(scoped, calls)

        upload_when_ready(scoped, name, body, wait)
        checks["scoped user can upload"] = True
        copy = scoped.get_object(Bucket=name, Key=KEY)["Body"].read()
        checks["download matches the original"] = (
            hashlib.sha256(copy).digest() == hashlib.sha256(body).digest())
        checks["scoped user cannot write elsewhere"] = denied(
            scoped.put_object, Bucket=name, Key="other/file.txt", Body=b"x")
        checks["scoped user cannot delete"] = denied(
            scoped.delete_object, Bucket=name, Key=KEY)
        checks["scoped user cannot list buckets"] = denied(scoped.list_buckets)
        public = boto3.client("s3", region_name=home, config=Config(signature_version=UNSIGNED))
        count_calls(public, calls)
        checks["public cannot read the file"] = denied(public.get_object, Bucket=name, Key=KEY)
    except (ClientError, BotoCoreError) as error:
        report["error"] = code(error) if isinstance(error, ClientError) else type(error).__name__
    finally:
        try:
            checks["everything deleted"] = cleanup(s3, iam, name)
        except (ClientError, BotoCoreError):
            checks["everything deleted"] = False
    reads = sum(n for c, n in calls.items() if c.startswith(("Get", "Head")))
    free = sum(n for c, n in calls.items() if c.startswith(FREE_REQUESTS))
    writes = sum(calls.values()) - reads - free
    storage = len(body) / 1024**3 * GB_MONTH * (time.time() - started) / (30 * 86400)
    report["estimate"] = {
        "write_and_list_requests": writes, "read_requests": reads,
        "cost_usd": round(writes * WRITE_RATE + reads * READ_RATE + storage, 6)}
    report["plan_after"] = plan()
    report["passed"] = "error" not in report and all(checks.values())
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="S3 practice run with full cleanup.")
    parser.add_argument("command", choices=["run", "cleanup"])
    parser.add_argument("--yes", action="store_true", help="skip the confirmation question")
    args = parser.parse_args(argv)
    try:
        if args.command == "cleanup":
            done = cleanup(boto3.client("s3", region_name=region()), boto3.client("iam"))
            print("Nothing is left." if done else "Some lab resources remain. See above.")
            return 0 if done else 1
        state = plan()
        print(f"Account plan: {state.get('plan', 'could not be read')}")
        if state.get("plan") != "FREE":
            print("This account is not confirmed as being on the Free plan, so usage may be billed."
                  "\nThe estimate for one run is well under one cent.")
        print("This creates one private S3 bucket and one limited IAM user, then deletes both.")
        if not args.yes and input("Type yes to continue: ").strip().lower() != "yes":
            print("Stopped. Nothing was created.")
            return 1
        report = run()
    except (ClientError, BotoCoreError) as error:
        print(f"AWS refused the request: {error}", file=sys.stderr)
        return 1
    Path("s3_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    print("\nSaved to s3_report.json.")
    if not report["checks"].get("everything deleted"):
        print("Cleanup did not finish. Run: python3 s3_lab.py cleanup", file=sys.stderr)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
