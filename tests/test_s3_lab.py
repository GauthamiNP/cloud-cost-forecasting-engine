"""Runs the lab against moto, a local AWS stand-in that enforces IAM policies."""

import json

import boto3
import pytest
from moto import mock_aws
from moto.core import set_initial_no_auth_action_count

from aws_lab import s3_lab as lab


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    monkeypatch.setattr(lab, "plan", lambda: {"plan": "FREE", "credits_left": 100.0})


def become_admin(monkeypatch):
    """Create an administrator, because moto checks permissions for every caller."""
    iam = boto3.client("iam")
    iam.create_user(UserName="admin")
    iam.put_user_policy(UserName="admin", PolicyName="all", PolicyDocument=json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}))
    key = iam.create_access_key(UserName="admin")["AccessKey"]
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", key["AccessKeyId"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", key["SecretAccessKey"])


@set_initial_no_auth_action_count(3)
@mock_aws
def test_run_checks_permissions_and_leaves_nothing(aws, monkeypatch):
    become_admin(monkeypatch)
    boto3.setup_default_session()
    report = lab.run(wait=0)
    assert report["passed"], report
    assert len(report["checks"]) == 7
    assert 0 < report["estimate"]["cost_usd"] < 0.001
    assert "cost-lab-" not in json.dumps(report)
    assert boto3.client("s3").list_buckets()["Buckets"] == []
    assert [u["UserName"] for u in boto3.client("iam").list_users()["Users"]] == ["admin"]


@mock_aws
def test_failed_run_still_cleans_up(aws, monkeypatch):
    boto3.setup_default_session()
    monkeypatch.setattr(lab, "upload_when_ready", lambda *a: (_ for _ in ()).throw(
        lab.ClientError({"Error": {"Code": "SlowDown"}}, "PutObject")))
    report = lab.run(wait=0)
    assert not report["passed"]
    assert report["error"] == "SlowDown"
    assert report["checks"]["everything deleted"]


@mock_aws
def test_cleanup_only_touches_lab_resources(aws):
    boto3.setup_default_session()
    s3, iam = boto3.client("s3"), boto3.client("iam")
    for name in ("cost-lab-mine", "my-photos", "cost-lab-untagged"):
        lab.create_bucket(s3, name)
    for name in ("cost-lab-mine", "my-photos"):
        s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [lab.TAG]})
    s3.put_object(Bucket="cost-lab-mine", Key="a", Body=b"1")
    iam.create_user(UserName="someone")
    assert lab.cleanup(s3, iam)
    assert {b["Name"] for b in s3.list_buckets()["Buckets"]} == {"my-photos", "cost-lab-untagged"}
    assert len(iam.list_users()["Users"]) == 1
