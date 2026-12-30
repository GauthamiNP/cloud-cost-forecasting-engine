"""Run the dashboard on one small EC2 server for up to two hours, then delete everything.

Made for AWS CloudShell. Needs an account on the AWS Free plan.

    python3 ec2_demo.py start        # create the server, install and test the app
    python3 ec2_demo.py allow <ip>   # let one more IP address open the app
    python3 ec2_demo.py finish       # save a report, delete everything and check that it is gone
    python3 ec2_demo.py credits      # show the credits left; run it a day later for actual use

The server terminates itself two hours after it starts, even if CloudShell is closed.
The report holds no account ID, IP address or resource ID.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError, WaiterError

REPO = "https://github.com/GauthamiNP/cloud-cost-forecasting-engine.git"
COMMIT = "5bec32a679b009b004cdf665b70fc7912286d647"
# Sizes with enough memory for the app, cheapest first: approximate US East dollars per hour, and
# the most that extra processor use can add per hour. The first one the Free Tier allows is used.
SIZES = {"t3.small": (0.0208, 2 * 0.8 * 0.05), "c7i-flex.large": (0.0848, 0.0),
         "m7i-flex.large": (0.0958, 0.0)}
IMAGE = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
DISK_GB = 12
MAX_MINUTES = 120
APP_PORT, STATUS_PORT = 8501, 8080
TAG = {"Key": "Project", "Value": "cloud-cost-forecasting-ec2-demo"}
MINE = [{"Name": "tag:Project", "Values": [TAG["Value"]]}]
LIVE = {"Name": "instance-state-name",
        "Values": ["pending", "running", "stopping", "stopped", "shutting-down"]}
# Approximate US East rates in dollars.
ADDRESS_HOUR, DISK_GB_HOUR = 0.005, 0.08 / 730
STATE, REPORT = Path("ec2_demo_state.json"), Path("ec2_report.json")

SERVER_SCRIPT = r"""#!/bin/bash
# The server deletes itself: shutting down terminates it. Two timers, in case one fails.
shutdown -h +@MINUTES@
setsid nohup bash -c 'sleep $((@MINUTES@ * 60 + 60)); poweroff' >/dev/null 2>&1 &

mkdir -p /srv/evidence
exec > >(tee /srv/evidence/log.txt) 2>&1
stage() { printf '{"stage": "%s", "tests": "%s", "python": "%s"}\n' "$1" "$TESTS" "$PY" \
    > /srv/evidence/tmp && mv /srv/evidence/tmp /srv/evidence/status.json; }
TESTS="" PY=""
stage installing
useradd --create-home app
cd /srv/evidence && setsid nohup runuser -u app -- python3 -m http.server @STATUS_PORT@ \
    >/dev/null 2>&1 &
trap 'stage failed; exit 1' ERR
set -E -o pipefail

fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile || true
dnf install -y -q git libgomp
for v in 3.13 3.12 3.11; do
    if dnf install -y -q python$v python$v-pip; then PY=$v; break; fi
done
[ -n "$PY" ]
cd /home/app
runuser -u app -- git clone -q @REPO@ src
cd src
runuser -u app -- git checkout -q @COMMIT@
runuser -u app -- python$PY -m venv /home/app/venv
mkdir -p /var/tmp/pip && chown app /var/tmp/pip
runuser -u app -- env TMPDIR=/var/tmp/pip /home/app/venv/bin/pip install -q --no-cache-dir \
    --only-binary=:all: --prefer-binary -r requirements-dev.txt
stage testing
runuser -u app -- env OMP_NUM_THREADS=1 /home/app/venv/bin/python -m pytest -q -W ignore \
    | tee /tmp/tests.txt
TESTS=$(grep -E '(passed|failed)' /tmp/tests.txt | tail -1 | tr -d '="')
setsid nohup runuser -u app -- /home/app/venv/bin/streamlit run streamlit_app.py \
    --server.port @APP_PORT@ --server.address 0.0.0.0 --server.headless true \
    > /srv/evidence/app.txt 2>&1 &
for i in $(seq 60); do
    if curl -fs http://localhost:@APP_PORT@/_stcore/health >/dev/null; then stage ready; exit 0; fi
    sleep 2
done
false
"""


class Stop(Exception):
    """A problem to show to the user without a traceback."""


def now() -> datetime:
    return datetime.now(timezone.utc)  # noqa: UP017


def code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


def server_script() -> str:
    text = SERVER_SCRIPT
    for name, value in {"MINUTES": MAX_MINUTES, "STATUS_PORT": STATUS_PORT, "APP_PORT": APP_PORT,
                        "REPO": REPO, "COMMIT": COMMIT}.items():
        text = text.replace(f"@{name}@", str(value))
    return text


def plan() -> dict:
    """Account plan and remaining credits, or empty when they cannot be read."""
    try:
        state = boto3.client("freetier", region_name="us-east-1").get_account_plan_state()
    except (ClientError, BotoCoreError):
        return {}
    return {"plan": state.get("accountPlanType"),
            "credits_left": (state.get("accountPlanRemainingCredits") or {}).get("amount")}


def fetch(url: str) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError):
        return None


def valid_ip(text: str) -> str:
    try:
        return str(ipaddress.IPv4Address(text.strip()))
    except ValueError:
        raise Stop(f"{text.strip()!r} is not an address like 203.0.113.7.") from None


def shell_ip() -> str | None:
    text = fetch("https://checkip.amazonaws.com")
    return valid_ip(text) if text else None


def instances(ec2, live_only: bool = True) -> list[dict]:
    pages = ec2.get_paginator("describe_instances").paginate(
        Filters=MINE + ([LIVE] if live_only else []))
    return [i for page in pages for r in page["Reservations"] for i in r["Instances"]]


def every(ec2, operation: str, key: str, **kwargs) -> list[dict]:
    """All results of a listing. AWS can return an empty page before the page with the answer."""
    return [x for page in ec2.get_paginator(operation).paginate(**kwargs) for x in page[key]]


def allow(ec2, group: str, ip: str) -> None:
    """Open the app and its status page to a single address."""
    try:
        ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=[
            {"IpProtocol": "tcp", "FromPort": port, "ToPort": port,
             "IpRanges": [{"CidrIp": f"{ip}/32"}]} for port in (APP_PORT, STATUS_PORT)])
    except ClientError as error:
        if code(error) != "InvalidPermission.Duplicate":
            raise


def tags(kind: str) -> list[dict]:
    return [{"ResourceType": kind, "Tags": [TAG, {"Key": "Name", "Value": "cost-demo"}]}]


def pick_size(ec2) -> str:
    """The cheapest suitable size that AWS lists as Free Tier eligible for this account."""
    eligible = {t["InstanceType"] for t in every(
        ec2, "describe_instance_types", "InstanceTypes",
        Filters=[{"Name": "free-tier-eligible", "Values": ["true"]}])}
    for size in SIZES:
        if size in eligible:
            return size
    raise Stop("No server size that fits the app is on this account's Free Tier list, so nothing "
               f"was created. AWS lists: {', '.join(sorted(eligible)) or 'none'}.")


def create(ec2, ips: list[str], size: str) -> tuple[str, str]:
    """Create a separate network, a closed firewall and one server. Returns server and group."""
    zones = every(ec2, "describe_instance_type_offerings", "InstanceTypeOfferings",
                  LocationType="availability-zone",
                  Filters=[{"Name": "instance-type", "Values": [size]}])
    if not zones:
        raise Stop(f"{size} is not offered in this Region, so nothing was created.")
    zone = zones[0]["Location"]
    vpc = ec2.create_vpc(CidrBlock="10.20.0.0/24", TagSpecifications=tags("vpc"))["Vpc"]["VpcId"]
    ec2.get_waiter("vpc_available").wait(VpcIds=[vpc])
    subnet = ec2.create_subnet(VpcId=vpc, CidrBlock="10.20.0.0/28", AvailabilityZone=zone,
                               TagSpecifications=tags("subnet"))["Subnet"]["SubnetId"]
    gateway = ec2.create_internet_gateway(
        TagSpecifications=tags("internet-gateway"))["InternetGateway"]["InternetGatewayId"]
    ec2.attach_internet_gateway(InternetGatewayId=gateway, VpcId=vpc)
    table = every(ec2, "describe_route_tables", "RouteTables",
                  Filters=[{"Name": "vpc-id", "Values": [vpc]}])[0]["RouteTableId"]
    ec2.create_route(RouteTableId=table, DestinationCidrBlock="0.0.0.0/0", GatewayId=gateway)
    group = ec2.create_security_group(
        GroupName="cost-demo", Description="Temporary dashboard demo", VpcId=vpc,
        TagSpecifications=tags("security-group"))["GroupId"]
    for ip in ips:
        allow(ec2, group, ip)
    image = boto3.client("ssm", region_name=ec2.meta.region_name).get_parameter(
        Name=IMAGE)["Parameter"]["Value"]
    server = ec2.run_instances(
        ImageId=image, InstanceType=size, MinCount=1, MaxCount=1, UserData=server_script(),
        InstanceInitiatedShutdownBehavior="terminate",
        MetadataOptions={"HttpTokens": "required", "HttpEndpoint": "enabled"},
        BlockDeviceMappings=[{"DeviceName": "/dev/xvda", "Ebs": {
            "VolumeSize": DISK_GB, "VolumeType": "gp3", "DeleteOnTermination": True}}],
        NetworkInterfaces=[{"DeviceIndex": 0, "SubnetId": subnet, "Groups": [group],
                            "AssociatePublicIpAddress": True}],
        TagSpecifications=tags("instance") + tags("volume"),
    )["Instances"][0]["InstanceId"]
    return server, group


def left_over(ec2) -> dict[str, list[str]]:
    """Everything from this demo that still exists, by type."""
    def ids(operation, key, field):
        return [x[field] for x in every(ec2, operation, key, Filters=MINE)]
    return {
        "servers": [i["InstanceId"] for i in instances(ec2)],
        "disks": ids("describe_volumes", "Volumes", "VolumeId"),
        "firewalls": ids("describe_security_groups", "SecurityGroups", "GroupId"),
        "gateways": ids("describe_internet_gateways", "InternetGateways", "InternetGatewayId"),
        "subnets": ids("describe_subnets", "Subnets", "SubnetId"),
        "networks": ids("describe_vpcs", "Vpcs", "VpcId"),
    }


def cleanup(ec2, pause: float = 10.0) -> dict[str, list[str]]:
    """Terminate the server, then delete the rest. Returns whatever is still there."""
    found = left_over(ec2)
    if found["servers"]:
        print("Terminating the server. This takes a minute or two.")
        ec2.terminate_instances(InstanceIds=found["servers"])
        try:
            ec2.get_waiter("instance_terminated").wait(InstanceIds=found["servers"])
        except WaiterError:
            print("The server is taking long to terminate.", file=sys.stderr)
    for attempt in range(9):  # AWS releases network parts a little after the server
        found = left_over(ec2)
        for gateway in found["gateways"]:
            for vpc in found["networks"]:
                attempt_delete(ec2.detach_internet_gateway, InternetGatewayId=gateway, VpcId=vpc)
            attempt_delete(ec2.delete_internet_gateway, InternetGatewayId=gateway)
        for group in found["firewalls"]:
            attempt_delete(ec2.delete_security_group, GroupId=group)
        for subnet in found["subnets"]:
            attempt_delete(ec2.delete_subnet, SubnetId=subnet)
        for vpc in found["networks"]:
            attempt_delete(ec2.delete_vpc, VpcId=vpc)
        found = left_over(ec2)
        if not any(found.values()):
            return found
        if attempt < 8:
            time.sleep(pause)
    return found


def attempt_delete(call, **kwargs) -> None:
    try:
        call(**kwargs)
    except ClientError:
        pass  # still in use or already gone; the next round and the final check decide


def estimate(minutes: float, size: str) -> dict[str, float]:
    hours = minutes / 60
    server_hour, burst_hour = SIZES[size]
    base = hours * (server_hour + ADDRESS_HOUR + DISK_GB * DISK_GB_HOUR)
    return {"likely_usd": round(base, 3), "at_most_usd": round(base + hours * burst_hour, 3)}


def wait_until_ready(ec2, server: str, group: str, limit: int = 1500, pause: float = 15) -> dict:
    ec2.get_waiter("instance_running").wait(InstanceIds=[server])
    address = ec2.describe_instances(
        InstanceIds=[server])["Reservations"][0]["Instances"][0]["PublicIpAddress"]
    url, status, last = f"http://{address}", {}, ""
    deadline = time.time() + limit
    while time.time() < deadline:
        text = fetch(f"{url}:{STATUS_PORT}/status.json")
        if text:
            status = json.loads(text)
            if status["stage"] != last:
                last = status["stage"]
                print(f"  {now():%H:%M} UTC  {last}")
            health = fetch(f"{url}:{APP_PORT}/_stcore/health") if last == "ready" else None
            if health and health.strip() == "ok":
                return {**status, "url": f"{url}:{APP_PORT}"}
            if last == "failed":
                break
        else:
            ip = shell_ip()  # CloudShell can change address between requests
            if ip:
                allow(ec2, group, ip)
        time.sleep(pause)
    log = fetch(f"{url}:{STATUS_PORT}/log.txt") or "The server could not be reached."
    Path("ec2_log.txt").write_text(log)
    print("\n".join(log.splitlines()[-25:]))
    raise Stop("The app did not start. The full log is in ec2_log.txt.")


def start(ec2, ask=input) -> int:
    if any(left_over(ec2).values()):
        raise Stop("A demo already exists. Run: python3 ec2_demo.py finish")
    before = plan()
    print(f"Account plan: {before.get('plan')}. Credits left: {before.get('credits_left')}")
    if before.get("plan") != "FREE":
        raise Stop("The Free plan could not be confirmed, so nothing was created.")
    size = pick_size(ec2)
    cost = estimate(MAX_MINUTES, size)
    print(f"This runs one {size} server for up to {MAX_MINUTES} minutes. Estimated credits: "
          f"${cost['likely_usd']:.2f}, at most ${cost['at_most_usd']:.2f}.")
    print("Only your own IP address will be able to open it. To find that address, open "
          "https://checkip.amazonaws.com in a new browser tab.")
    ips = [valid_ip(ask("Your IP address: "))]
    if ask("Type yes to create the server: ").strip().lower() != "yes":
        raise Stop("Stopped. Nothing was created.")
    ips += [ip for ip in [shell_ip()] if ip and ip not in ips]
    try:
        server, group = create(ec2, ips, size)
        launched = now()
        state = {"launched": launched.isoformat(), "plan_before": before, "size": size}
        STATE.write_text(json.dumps(state))
        print("Server created. Installing and testing the app takes about 5 to 10 minutes.")
        result = wait_until_ready(ec2, server, group)
    except BaseException as error:
        print("Something went wrong or was interrupted, so everything is being deleted.")
        gone = not any(cleanup(ec2).values())
        print("Everything was deleted." if gone else "Run: python3 ec2_demo.py finish")
        if isinstance(error, KeyboardInterrupt):
            raise Stop("Interrupted.") from None
        raise
    state.update(tests=result["tests"], python=result["python"], app_answered=True,
                 minutes_to_ready=round((now() - launched).total_seconds() / 60, 1))
    STATE.write_text(json.dumps(state))
    print(f"\nTests on the server: {result['tests']}")
    print(f"Open the app: {result['url']}")
    print("Take your screenshots, then run: python3 ec2_demo.py finish")
    print(f"The server terminates itself {MAX_MINUTES} minutes after it started.")
    return 0


def finish(ec2) -> int:
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    running = bool(instances(ec2))
    found = cleanup(ec2)
    gone = {f"no {kind} left": not ids for kind, ids in found.items()}
    minutes = None
    if state:
        elapsed = (now() - datetime.fromisoformat(state["launched"])).total_seconds() / 60
        minutes = round(min(elapsed, MAX_MINUTES) if not running else elapsed, 1)
        minutes = state.setdefault("minutes", minutes)  # keep the first value if run again
        STATE.write_text(json.dumps(state))
    report = {
        "server": state.get("size"), "region": ec2.meta.region_name, "app_version": COMMIT[:7],
        "started": state.get("launched", "")[:16], "minutes_running": minutes,
        "minutes_to_ready": state.get("minutes_to_ready"), "python": state.get("python"),
        "tests_on_server": state.get("tests"), "app_answered": state.get("app_answered", False),
        "cleanup": gone, "estimated_credits": estimate(minutes, state["size"]) if minutes else None,
        "plan_before": state.get("plan_before"), "plan_after": plan(),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if all(gone.values()):
        print("\nEverything is deleted. Run this tomorrow to see the credits actually used:"
              "\npython3 ec2_demo.py credits")
        return 0
    print("\nSome parts are still there. Wait two minutes and run finish again.", file=sys.stderr)
    return 1


def credits() -> int:
    current = plan()
    print(f"Plan: {current.get('plan')}. Credits left: {current.get('credits_left')}")
    if STATE.exists():
        first = json.loads(STATE.read_text()).get("plan_before", {}).get("credits_left")
        if first is not None and current.get("credits_left") is not None:
            print(f"Used since just before the demo: ${first - current['credits_left']:.2f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Temporary EC2 demo with full cleanup.")
    parser.add_argument("command", choices=["start", "allow", "finish", "credits"])
    parser.add_argument("ip", nargs="?", help="address to allow")
    args = parser.parse_args(argv)
    try:
        if args.command == "credits":
            return credits()
        region = boto3.session.Session().region_name
        if not region:
            raise Stop("No AWS Region is set. Run this in AWS CloudShell.")
        ec2 = boto3.client("ec2", region_name=region)
        if args.command == "start":
            return start(ec2)
        if args.command == "finish":
            return finish(ec2)
        groups = left_over(ec2)["firewalls"]
        if not groups or not args.ip:
            raise Stop("Start the demo first, then run: python3 ec2_demo.py allow <ip>")
        allow(ec2, groups[0], valid_ip(args.ip))
        print("Allowed. Reload the app.")
        return 0
    except Stop as error:
        print(error, file=sys.stderr)
    except (ClientError, BotoCoreError) as error:
        print(f"AWS refused the request: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
