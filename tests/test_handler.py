import datetime as dt
import os
import sys

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import handler

TODAY = dt.date(2026, 1, 15)


def history(svc, normal, latest, acct="111111111111"):
    """7 baseline days at `normal`, then yesterday = `latest`."""
    costs = {}
    for i in range(2, 9):
        costs[((TODAY - dt.timedelta(days=i)).isoformat(), acct, svc)] = normal
    costs[((TODAY - dt.timedelta(days=1)).isoformat(), acct, svc)] = latest
    return costs


def spikes(costs, sent=None, **kw):
    days = [TODAY - dt.timedelta(days=1), TODAY]
    return handler.find_spikes(costs, days, sent or {}, **kw)


def test_real_spike_detected():
    assert len(spikes(history("EC2", 10, 30))) == 1


def test_below_ratio_ignored():
    assert spikes(history("EC2", 100, 140)) == []  # 1.4x


def test_ratio_met_but_rise_too_small():
    assert spikes(history("SQS", 0.5, 1.5)) == []  # 3x but only $1 more


def test_new_service_counts_as_spike():
    s = spikes(history("Bedrock", 0, 5))
    assert len(s) == 1 and s[0][4] == 0


def test_already_sent_is_suppressed():
    costs = history("EC2", 10, 30)
    key = f"{(TODAY - dt.timedelta(days=1)).isoformat()}|111111111111|EC2"
    assert spikes(costs, sent={key: "x"}) == []


def test_ignored_service():
    assert spikes(history("EC2", 10, 30), ignore={"EC2"}) == []


def test_running_total_today_is_checked():
    costs = history("EC2", 10, 0)
    costs[(TODAY.isoformat(), "111111111111", "EC2")] = 25
    assert [s[0] for s in spikes(costs)] == [TODAY.isoformat()]


def test_message_mentions_rule_and_partial_day():
    costs = history("EC2", 10, 0)
    costs[(TODAY.isoformat(), "111111111111", "EC2")] = 25
    msg = handler.format_message(spikes(costs), TODAY)
    assert "running total" in msg and "Rule:" in msg


def test_fetch_costs_paginates():
    class FakeCE:
        calls = 0

        def get_cost_and_usage(self, **kw):
            self.calls += 1
            page = {"ResultsByTime": [{"TimePeriod": {"Start": f"2026-01-0{self.calls}"},
                    "Groups": [{"Keys": ["1", "EC2"], "Metrics": {"UnblendedCost": {"Amount": "4"}}}]}]}
            if self.calls == 1:
                page["NextPageToken"] = "t"
            return page

    out = handler.fetch_costs(FakeCE(), TODAY, TODAY)
    assert len(out) == 2
