import json

import boto3
import pytest
from moto import mock_aws

from aws_lab import ec2_demo as demo


@pytest.fixture
def ec2(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    monkeypatch.setattr(demo, "plan", lambda: {"plan": "FREE", "credits_left": 100.0})
    monkeypatch.setattr(demo, "shell_ip", lambda: "198.51.100.9")
    monkeypatch.setattr(demo.time, "sleep", lambda s: None)
    with mock_aws():
        boto3.setup_default_session()
        yield boto3.client("ec2")


def answers(*values):
    it = iter(values)
    return lambda prompt: next(it)


def pages(stage):
    def fetch(url):
        if url.endswith("status.json"):
            return json.dumps({"stage": stage, "tests": "40 passed", "python": "3.13"})
        return "ok" if url.endswith("health") else "log line"
    return fetch


def nothing_left(ec2):
    return not any(demo.left_over(ec2).values())


def test_start_then_finish(ec2, monkeypatch, capsys):
    monkeypatch.setattr(demo, "fetch", pages("ready"))
    vpcs = len(ec2.describe_vpcs()["Vpcs"])
    assert demo.start(ec2, answers("203.0.113.7", "yes")) == 0
    [server] = demo.instances(ec2)
    assert server["InstanceType"] == "t3.small"
    attr = ec2.describe_instance_attribute(
        InstanceId=server["InstanceId"], Attribute="instanceInitiatedShutdownBehavior")
    assert attr["InstanceInitiatedShutdownBehavior"]["Value"] == "terminate"
    [group] = ec2.describe_security_groups(Filters=demo.MINE)["SecurityGroups"]
    open_to = {r["CidrIp"] for p in group["IpPermissions"] for r in p["IpRanges"]}
    assert open_to == {"203.0.113.7/32", "198.51.100.9/32"}
    demo.allow(ec2, group["GroupId"], "203.0.113.7")  # twice is fine
    assert demo.main(["allow", "192.0.2.1"]) == 0
    with pytest.raises(demo.Stop, match="already exists"):
        demo.start(ec2, answers())
    assert demo.finish(ec2) == 0
    assert nothing_left(ec2)
    assert len(ec2.describe_vpcs()["Vpcs"]) == vpcs
    text = demo.REPORT.read_text()
    report = json.loads(text)
    assert all(report["cleanup"].values()) and report["tests_on_server"] == "40 passed"
    assert "203.0.113" not in text and server["InstanceId"] not in text
    assert demo.finish(ec2) == 0


def test_failure_on_the_server_deletes_everything(ec2, monkeypatch):
    monkeypatch.setattr(demo, "fetch", pages("failed"))
    with pytest.raises(demo.Stop, match="did not start"):
        demo.start(ec2, answers("203.0.113.7", "yes"))
    assert nothing_left(ec2)


def test_partial_creation_is_deleted(ec2, monkeypatch):
    monkeypatch.setattr(demo, "allow", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(demo.Stop, match="Interrupted"):
        demo.start(ec2, answers("203.0.113.7", "yes"))
    assert nothing_left(ec2)


@pytest.mark.parametrize("plan", [{}, {"plan": "PAID", "credits_left": 5}])
def test_only_runs_on_the_free_plan(ec2, monkeypatch, plan):
    monkeypatch.setattr(demo, "plan", lambda: plan)
    with pytest.raises(demo.Stop, match="Free plan"):
        demo.start(ec2, answers())
    assert nothing_left(ec2)


def test_bad_ip_and_no_confirmation_create_nothing(ec2):
    for replies in (["my ip"], ["203.0.113.7", "no"]):
        with pytest.raises(demo.Stop):
            demo.start(ec2, answers(*replies))
    assert nothing_left(ec2)


def test_script_is_filled_in_and_small_enough():
    text = demo.server_script()
    assert "@" not in text.replace("$@", "")
    assert len(text) < 16000
    assert demo.estimate(120, "t3.small")["likely_usd"] < 0.06


def paged(*pages):
    """A client whose type list arrives in the given pages."""
    class Client:
        def get_paginator(self, name):
            assert name == "describe_instance_types"
            return self

        def paginate(self, Filters):
            assert Filters == [{"Name": "free-tier-eligible", "Values": ["true"]}]
            return [{"InstanceTypes": [{"InstanceType": n} for n in page]} for page in pages]
    return Client()


def test_size_is_found_on_a_later_page_and_cheapest_wins():
    assert demo.pick_size(paged([], ["m7i-flex.large"], ["t3.micro", "t3.small"])) == "t3.small"
    assert demo.pick_size(paged(["t3.micro", "m7i-flex.large"])) == "m7i-flex.large"
    with pytest.raises(demo.Stop, match="t3.micro"):
        demo.pick_size(paged([], ["t3.micro"]))
    assert demo.estimate(120, "m7i-flex.large")["at_most_usd"] < 0.21
