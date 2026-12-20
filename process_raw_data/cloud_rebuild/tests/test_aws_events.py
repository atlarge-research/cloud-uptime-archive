"""Tests for aws_events (phase 3) and review_url detection.

Fixtures: tests/fixtures/aws_status_feed/entries_events.jsonl (latest version of every feed post
of 2017-02-28, 2020-11-25, 2021-12-07 and 2019-08-31), entries_review.jsonl (incl. the Kinesis
"Additional Information" follow-up) and the Health Dashboard fixtures.
"""

import json
from pathlib import Path

import pandas as pd
import pytest

from cloud_rebuild import schema
from cloud_rebuild.sources import aws_common as ac
from cloud_rebuild.sources import aws_events as ae
from cloud_rebuild.sources import aws_health_dashboard as hd
from cloud_rebuild.sources import aws_status_feed as feed

FIX = Path(__file__).parent / "fixtures"


def T(s):
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture(scope="module")
def sources():
    rows = []
    for name in ("entries_events.jsonl", "entries_review.jsonl"):
        rows += [json.loads(line) for line in (FIX / "aws_status_feed" / name).read_text().splitlines()]
    e = pd.DataFrame(rows).drop_duplicates(["service", "date", "description", "status"])
    for c in ("first_seen", "last_seen"):
        e[c] = pd.to_datetime(e[c], utc=True)
    f = schema.conform(feed.build(e))
    fi = schema.conform(ac.impacts(f), schema.IMPACT_COLUMNS)
    history, overview = hd.read_pulls(FIX / "aws_health_dashboard")
    raw = hd.build(history, overview)
    h = schema.conform(raw)
    hi = schema.conform(ac.impacts(h, dict(zip(raw["incident_id"], raw["_impacted"]))), schema.IMPACT_COLUMNS)
    return f, h, fi, hi


@pytest.fixture(scope="module")
def events(sources):
    ev, imp = ae.build(*sources)
    ev = schema.conform(ev)
    imp = schema.conform(imp, schema.IMPACT_COLUMNS)
    assert schema.validate(ev) == []
    assert schema.validate_impacts(imp, ev) == []
    return ev.set_index("incident_id"), imp


def test_review_url(sources):
    f, h, _, _ = sources
    f = f.set_index("incident_id")
    assert f.loc["s3-us-standard|1488310593", "review_url"] == "https://aws.amazon.com/message/41926/"
    # the PES link comes with the follow-up post, attached to the Kinesis incident
    assert f.loc["kinesis-us-east-1|1606314960", "review_url"] == "https://aws.amazon.com/message/11201/"
    assert f.loc["ec2-us-east-1|1638895771", "review_url"] == "https://aws.amazon.com/message/12721/"
    assert f.loc["elb-us-west-2|1630435612", "review_url"] == ""
    # Health Dashboard: the link is in the raw message HTML ("... are now available <a href=...>here</a>")
    chk = ac.check_pes(["https://aws.amazon.com/message/74876/", "https://aws.amazon.com/message/41926/"])
    assert set(chk["found"]) == {"74876-2", "41926"} and "11201" in chk["missing"]


def test_known_events_are_one_row(events):
    ev, imp = events
    s3 = ev.loc["aws-event:ec2-us-east-1|1488310666"]  # S3 us-east-1 2017-02-28: 49 posts
    assert "posts:49" in s3.time_flags and s3.review_url == "https://aws.amazon.com/message/41926/"
    assert s3.start_time == T("2017-02-28 17:37") and s3.regions == "us-east-1"
    assert "s3-us-standard" in s3.service_id.split(";")
    k = ev.loc["aws-event:kinesis-us-east-1|1606314960"]  # Kinesis 2020-11-25: 10 us-east-1 posts + CloudFront
    assert "posts:11" in k.time_flags and k.title == "[RESOLVED] Increased API Error Rates"
    assert k.review_url == "https://aws.amazon.com/message/11201/"
    d = [i for i, r in ev.iterrows() if r.review_url == "https://aws.amazon.com/message/12721/"]
    assert len(d) == 1 and "posts:9" in ev.loc[d[0], "time_flags"]  # us-east-1 2021-12-07
    # impacts keep one row per original post, with its own times
    rows = imp[imp.incident_id == "aws-event:ec2-us-east-1|1488310666"]
    assert rows.source_id.nunique() == 49
    lam = rows[rows.source_id == "lambda-us-east-1|1488310576"].iloc[0]
    assert (lam.service, lam.region, lam.end_time) == ("lambda", "us-east-1", T("2017-03-01 02:45"))


def test_unrelated_posts_stay_separate(events):
    ev, imp = events
    # 2019-08-31 us-east-1 (one-AZ power loss): EC2 / RDS / WorkSpaces posts, not joined with the
    # other days' events; every event's posts start within one day of each other
    aug31 = ev[ev.start_time.dt.strftime("%Y-%m-%d") == "2019-08-31"]
    assert 1 <= len(aug31) <= 2
    spread = imp.groupby("incident_id").start_time.agg(lambda s: s.max() - s.min())
    assert (spread <= pd.Timedelta("1D")).all()
    s3, kin = "aws-event:ec2-us-east-1|1488310666", "aws-event:kinesis-us-east-1|1606314960"
    assert not set(imp[imp.incident_id == s3].source_id) & set(imp[imp.incident_id == kin].source_id)


def test_pair_rule():
    def post(**k):
        base = dict(review_url="", regions="us-east-1", start_time=T("2020-01-01 10:00"), end_time=T("2020-01-01 12:00"),
                    start_precision_min=1, first_notification=T("2020-01-01 10:30"))
        base.update(k)
        return pd.Series(base)
    a = post()
    assert ae.pair_rule(a, post(start_time=T("2020-01-01 10:20"))) == "same_region_time"
    assert ae.pair_rule(a, post(regions="eu-west-1", start_time=T("2020-01-01 10:20"))) == ""
    assert ae.pair_rule(a, post(regions="", start_time=T("2020-01-01 10:20"))) == "global_service_time"
    # overlapping windows in a busy region but starts and first notifications far apart -> separate
    assert ae.pair_rule(a, post(start_time=T("2020-01-01 11:00"), first_notification=T("2020-01-01 11:30"))) == ""
    assert ae.pair_rule(a, post(start_time=T("2020-01-02 10:00"), end_time=T("2020-01-02 11:00"),
                                review_url="x")) == ""
    assert ae.pair_rule(post(review_url="x"), post(start_time=T("2020-01-05 10:00"), end_time=T("2020-01-05 11:00"),
                                                    review_url="x")) == "review_url"


def test_hd_events_kept_and_overlap_replaced(events, sources):
    ev, imp = events
    _, h, _, _ = sources
    for k in h.incident_id:
        assert k in ev.index and "posts:1" in ev.loc[k, "time_flags"]
    rows = imp[imp.incident_id == "multipleservices-us-east-1|1722379253"]
    assert set(rows.source_id) == {"multipleservices-us-east-1|1722379253"} and len(rows) > 50


def test_pair_scores():
    s = ae.pair_scores({"a": 1, "b": 1, "c": 2}, {"a": "x", "b": "x", "c": "x"})
    assert (s["precision"], s["recall"]) == (1.0, 1 / 3)


def test_review_url_from_pes_list(events):
    # Kinesis 2024-07-30 (PES 073024) is on the official list but the HD event has no link:
    # matched by date, region (us-east-1) and service (kinesis among the impacted services)
    ev, _ = events
    r = ev.loc["multipleservices-us-east-1|1722379253"]
    assert r.review_url == "https://aws.amazon.com/message/073024/" and "review_url_from_pes_list" in r.time_flags
    assert "073024" not in ac.check_pes(ev.review_url)["missing"]
    # two matching events -> nothing filled
    two = pd.DataFrame({"incident_id": ["a", "b"], "start_time": [T("2024-07-30 21:45")] * 2,
                        "regions": ["us-east-1"] * 2, "review_url": ["", ""], "time_flags": ["", ""]})
    imp = pd.DataFrame({"event": ["a", "b"], "service": ["kinesis", "kinesis"]})
    assert "073024" not in ae.fill_from_pes_list(two, imp) and set(two.review_url) == {""}
