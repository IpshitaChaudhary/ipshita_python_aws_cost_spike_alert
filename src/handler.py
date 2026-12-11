"""Cost spike alert: email when a service's daily cost jumps well above normal.

A (day, account, service) is a spike when its cost is both
  * >= RATIO x its average over the previous BASELINE_DAYS days, and
  * >= MIN_RISE dollars above that average.
Each (day, account, service) alerts once; today's figure is the running total so far.
"""

import datetime as dt
import json
import os

import boto3

RATIO = float(os.environ.get("SPIKE_RATIO", "1.5"))
MIN_RISE = float(os.environ.get("MIN_DAILY_RISE", "2"))  # USD/day above normal
BASELINE_DAYS = int(os.environ.get("BASELINE_DAYS", "7"))
STATE_PARAM = os.environ.get("STATE_PARAM", "/cost-spike-alert/sent")
IGNORE = {s.strip() for s in os.environ.get("IGNORE_SERVICES", "").split(",") if s.strip()}
ACCOUNT_NAMES = json.loads(os.environ.get("ACCOUNT_NAMES", "{}"))


def fetch_costs(ce, start, end):
    """Return {(day, account, service): usd} for usage charges, following pagination."""
    out, token = {}, None
    while True:
        kw = {
            "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost"],
            "Filter": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Usage"]}},
            "GroupBy": [
                {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"},
                {"Type": "DIMENSION", "Key": "SERVICE"},
            ],
        }
        if token:
            kw["NextPageToken"] = token
        resp = ce.get_cost_and_usage(**kw)
        for day in resp["ResultsByTime"]:
            d = day["TimePeriod"]["Start"]
            for g in day["Groups"]:
                acct, svc = g["Keys"]
                out[(d, acct, svc)] = float(g["Metrics"]["UnblendedCost"]["Amount"])
        token = resp.get("NextPageToken")
        if not token:
            return out


def find_spikes(costs, check_days, already_sent, ratio=RATIO, min_rise=MIN_RISE,
                baseline_days=BASELINE_DAYS, ignore=frozenset()):
    """Pure detection logic. Returns [(day, account, service, cost, normal)] sorted by cost."""
    spikes = []
    for check_day in check_days:
        base = [(check_day - dt.timedelta(days=i)).isoformat() for i in range(1, baseline_days + 1)]
        for (d, acct, svc), cost in costs.items():
            if d != check_day.isoformat() or svc in ignore:
                continue
            normal = sum(costs.get((b, acct, svc), 0.0) for b in base) / baseline_days
            if cost < ratio * normal or cost - normal < min_rise:
                continue
            if f"{d}|{acct}|{svc}" in already_sent:
                continue
            spikes.append((d, acct, svc, cost, normal))
    return sorted(spikes, key=lambda s: -s[3])


def format_message(spikes, today, ratio=RATIO, min_rise=MIN_RISE, baseline_days=BASELINE_DAYS):
    lines = ["Daily AWS cost spike detected (cost data lags usage by ~8-24 h).", ""]
    for d, acct, svc, cost, normal in spikes:
        name = ACCOUNT_NAMES.get(acct, acct)
        times = f"{cost / normal:.1f}x" if normal >= 0.01 else "new"
        partial = " (running total, day not over)" if d == today.isoformat() else ""
        lines.append(f"- {svc} | {name} | {d}{partial}: ${cost:,.2f} vs normal ${normal:,.2f}/day ({times})")
    lines += ["", f"Rule: >= {ratio}x the {baseline_days}-day average and >= ${min_rise:g}/day above it."]
    return "\n".join(lines)


def load_sent(ssm):
    try:
        return json.loads(ssm.get_parameter(Name=STATE_PARAM)["Parameter"]["Value"])
    except ssm.exceptions.ParameterNotFound:
        return {}


def save_sent(ssm, sent, today):
    cutoff = (today - dt.timedelta(days=14)).isoformat()
    sent = {k: v for k, v in sent.items() if v >= cutoff}
    ssm.put_parameter(Name=STATE_PARAM, Value=json.dumps(sent), Type="String", Overwrite=True)


def lambda_handler(event, context, today=None):
    ce = boto3.client("ce", region_name="us-east-1")
    sns, ssm = boto3.client("sns"), boto3.client("ssm")
    today = today or dt.datetime.now(dt.UTC).date()
    costs = fetch_costs(ce, today - dt.timedelta(days=BASELINE_DAYS + 1), today + dt.timedelta(days=1))
    sent = load_sent(ssm)
    spikes = find_spikes(costs, [today - dt.timedelta(days=1), today], sent, ignore=IGNORE)
    if spikes:
        for d, acct, svc, *_ in spikes:
            sent[f"{d}|{acct}|{svc}"] = today.isoformat()
        top = spikes[0]
        sns.publish(
            TopicArn=os.environ["TOPIC_ARN"],
            Subject=f"AWS cost spike: {top[2]} ${top[3]:,.0f}/day"[:100],
            Message=format_message(spikes, today),
        )
        save_sent(ssm, sent, today)
    return {"spikes": len(spikes)}
