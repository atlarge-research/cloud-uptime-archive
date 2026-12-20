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
    # legacy /message/74876/ (redirects to the AWS homepage) is normalised to the canonical id;
    # coverage is checked on exact ids only
    url, flags = ac.review_url(['<a href="http://aws.amazon.com/message/74876/">here</a>'])
    assert url == "https://aws.amazon.com/message/74876-2/" and flags == ["review_url_alias_normalised"]
    chk = ac.check_pes(["https://aws.amazon.com/message/74876/", "https://aws.amazon.com/message/41926/"])
    assert chk["found"] == ["41926"] and chk["not_official"] == ["74876"]
    assert bool(f.loc["s3-us-standard|1488310593", "has_review"]) and not bool(f.loc["elb-us-west-2|1630435612", "has_review"])


def test_known_events_are_one_row(events):
    ev, imp = events
    s3 = ev.loc["aws-event:ec2-us-east-1|1488310666"]  # S3 us-east-1 2017-02-28: 49 posts
    assert "posts:49" in s3.time_flags and s3.review_url == "https://aws.amazon.com/message/41926/"
    assert s3.start_time == T("2017-02-28 17:37") and s3.regions == "us-east-1"
    assert "s3-us-standard" in s3.service_id.split(";")
    k = ev.loc["aws-event:kinesis-us-east-1|1606314960"]  # Kinesis 2020-11-25: 10 us-east-1 posts
    assert "posts:11" in k.time_flags  # + CloudFront, whose text names the Kinesis issue
    assert "grouped_by:text_reference(cloudfront|1606320420->kinesis-us-east-1|1606314960)" in k.time_flags and k.title == "[RESOLVED] Increased API Error Rates"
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
    spread = imp.groupby("incident_id").start_time.agg(lambda s: s.max() - s.min())
    assert (spread <= pd.Timedelta("1D")).all()
    s3, kin = "aws-event:ec2-us-east-1|1488310666", "aws-event:kinesis-us-east-1|1606314960"
    assert not set(imp[imp.incident_id == s3].source_id) & set(imp[imp.incident_id == kin].source_id)


def test_pair_rule():
    def post(**k):
        base = dict(review_url="", regions="us-east-1", service_id="ec2-us-east-1", service_name="Amazon EC2 (N. Virginia)",
                    description="Errors in the US-EAST-1 Region.", start_time=T("2020-01-01 10:00"),
                    end_time=T("2020-01-01 12:00"), start_precision_min=1, first_notification=T("2020-01-01 10:30"))
        base.update(k)
        return pd.Series(base)
    a = post()
    lam = dict(service_id="lambda-us-east-1", service_name="AWS Lambda (N. Virginia)")
    assert pair_rule_(a, post(**lam)) == "same_onset"
    assert pair_rule_(a, post(**lam, start_time=T("2020-01-01 10:04"), end_time=T("2020-01-01 12:10"))) == "near_identical_window"
    # different stated onsets 20 min apart: notifications agreeing is not enough
    assert pair_rule_(a, post(**lam, start_time=T("2020-01-01 10:20"))) == ""
    # ... a text reference to the other's service is
    assert pair_rule_(a, post(**lam, start_time=T("2020-01-01 10:20"),
                              description="Lambda invokes failed due to the EC2 networking issue.")) == "text_reference"
    # a service without region is not a wildcard
    glob = dict(regions="", service_id="cloudfront", service_name="Amazon CloudFront")
    assert pair_rule_(a, post(**glob)) == ""
    assert pair_rule_(post(**glob, description="Delays caused by the EC2 issue."), a) == "text_reference"
    assert pair_rule_(a, post(**lam, regions="eu-west-1")) == ""
    # same PES link: joined whatever the timing
    assert pair_rule_(post(review_url="x"), post(**lam, start_time=T("2020-01-05 10:00"),
                                                  end_time=T("2020-01-05 11:00"), review_url="x")) == "review_url"
    # single-AZ physical cause, onsets an hour apart
    az = "connectivity issues in a single Availability Zone in the US-EAST-1 Region"
    assert pair_rule_(post(description="At 4:33 AM PDT a datacenter saw a failure of utility power; " + az),
                      post(**lam, description="Beginning at 5:40 AM PDT, " + az, start_time=T("2020-01-01 11:07"))) \
        == "same_az_cause"


def pair_rule_(a, b):
    return ae.pair_rule(a, b)


def test_no_transitive_chains_and_negative_same_region(events):
    ev, imp = events
    # 2021-12-22 us-east-1: EC2 single-data-center power loss (12:11Z) is not the SSO / Directory
    # Service event (12:09Z), whose texts never mention power; SSO hands over to Directory Service.
    sso = imp[imp.source_id == "sso-us-east-1|1640193970"].incident_id.iloc[0]
    ds = imp[imp.source_id == "directoryservice-us-east-1|1640203590"].incident_id.iloc[0]
    ec2 = imp[imp.source_id == "ec2-us-east-1|1640176551"].incident_id.iloc[0]
    assert sso == ds != ec2
    assert "posts:2" in ev.loc[sso, "time_flags"]
    # 2020-10-09 us-east-1: EC2 VPC cell issue and the Lambda invoke issue 58 min later stay separate
    e1 = imp[imp.source_id == "ec2-us-east-1|1602233331"].incident_id.iloc[0]
    l1 = imp[imp.source_id == "lambda-us-east-1|1602234228"].incident_id.iloc[0]
    assert e1 != l1
    # every member of a multi-post event has an evidence edge recorded
    for k, r in ev.iterrows():
        n = int(r.time_flags.split("posts:")[1].split(";")[0])
        assert r.time_flags.count("grouped_by:") == n - 1


def test_power_loss_2019_08_31_one_event(events):
    # EC2 states the onset "At 4:33 AM PDT ... saw a failure of utility power"; RDS and WorkSpaces
    # describe the same single-AZ impact (WorkSpaces: "loss of power") -> one event by same_az_cause
    ev, imp = events
    ids = {imp[imp.source_id == s].incident_id.iloc[0] for s in
           ("ec2-us-east-1|1567257765", "rds-us-east-1|1567260966", "workspaces-us-east-1|1567259752")}
    assert len(ids) == 1
    e = ev.loc[ids.pop()]
    assert e.start_time == T("2019-08-31 11:33") and "same_az_cause" in e.time_flags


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
