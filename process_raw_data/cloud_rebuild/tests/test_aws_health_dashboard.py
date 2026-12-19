"""Tests for the AWS Health Dashboard pulls.

Fixtures under tests/fixtures/aws_health_dashboard/ are trimmed real pull files (same
names as in aws_new_data.zip; the 2024may27 overview keeps the stray trailing character).
"""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from cloud_rebuild import schema
from cloud_rebuild.sources import aws_health_dashboard as hd

FIX = Path(__file__).parent / "fixtures" / "aws_health_dashboard"


def T(s):
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture(scope="module")
def built():
    history, overview = hd.read_pulls(FIX)
    raw = hd.build(history, overview)
    df = schema.conform(raw)
    assert schema.validate(df) == []
    return raw.set_index("incident_id"), df


def test_pull_dates():
    assert hd.pull_date("2024april11_history_events.json") == datetime(2024, 4, 11, tzinfo=timezone.utc)
    assert hd.pull_date("2023june14_service_overview.json") == datetime(2023, 6, 14, tzinfo=timezone.utc)


def test_dedup_across_pulls(built):
    raw, _ = built
    assert raw.loc["billingconsole|1681656108", "pulls"] == "2023-05-19;2024-04-11"
    assert raw.index.is_unique


def test_times_from_text_in_pdt(built):
    raw, _ = built
    r = raw.loc["apigateway-eu-west-1|1652721211"]  # "Between 9:39 AM and 10:27 AM PDT"
    assert r.start_time == T("2022-05-16 16:39") and r.end_time == T("2022-05-16 17:27")
    assert r.first_notification == T("2022-05-16 17:13:31") and r.time_source == "text"
    # impacted services are in the same region -> still regional
    assert r.regions == "eu-west-1" and r.scope == "regional" and r.location_raw == "Ireland"


def test_known_incidents(built):
    raw, _ = built
    r = raw.loc["connect-us-east-1|1686686723"]  # Lambda us-east-1, 2023-06-13
    assert r.start_time == T("2023-06-13 18:49")
    r = raw.loc["multipleservices-us-east-1|1722379253"]  # Kinesis us-east-1, 2024-07-30
    assert r.start_time == T("2024-07-30 21:45") and r.time_source == "text+notification"
    assert r.end_time == r.last_notification


def test_global_service_regions_from_text(built):
    raw, _ = built
    r = raw.loc["iam|1724923860"]
    assert r.location_source == "text" and r.scope == "multi_region" and "us-gov-west-1" in r.regions.split(";")
    r = raw.loc["route53|1729796460"]  # "... in all regions"
    assert r.regions == "" and r.location_source == "none" and r.scope == "global"
