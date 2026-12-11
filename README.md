# ipshita_python_aws_cost_spike_alert

A small serverless alerter that emails you when an AWS service's daily cost jumps well above normal. It reads Cost Explorer, so it also works where Cost Anomaly Detection is unavailable (for example under Billing Transfer).

## How it works

Every 6 hours an EventBridge rule runs a Python 3.12 Lambda that:

1. Pulls daily usage cost per linked account and service for the last 8 days.
2. Compares yesterday and today's running total with the average of the 7 days before each.
3. Flags a spike only if **both** hold: cost >= `SPIKE_RATIO` x normal (default 1.5) **and** cost - normal >= `MIN_DAILY_RISE` dollars (default 2). The ratio catches real jumps; the dollar floor ignores noise on cheap services.
4. Sends one SNS email listing all new spikes. Each (day, account, service) alerts once; state lives in an SSM parameter and is pruned after 14 days.

Today's figure is the running total so far, so a spike is caught the same day, not tomorrow. Cost data lags usage by ~8-24 h.

## Deploy

```bash
cd terraform
terraform init
terraform apply -var 'alert_emails=["you@example.com"]'
```

Confirm the SNS subscription email. Optional variables: `spike_ratio`, `min_daily_rise`, `schedule`, `ignore_services`, `account_names`.

IAM is least-privilege: `ce:GetCostAndUsage` (no resource-level support), `sns:Publish` on the one topic, and get/put on the one SSM parameter.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
ruff check . && pytest -q
```

Detection is a pure function (`find_spikes`), so the tests need no AWS mocking.
