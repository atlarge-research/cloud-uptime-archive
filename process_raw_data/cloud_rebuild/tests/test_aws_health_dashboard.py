"""Tests for the AWS Health Dashboard pulls.

Fixtures under tests/fixtures/aws_health_dashboard/ are trimmed real pull files (same
names as in aws_new_data.zip; the 2024may27 overview keeps the stray trailing character).
"""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from cloud_rebuild import schema
from cloud_rebuild.sources import aws_common as ac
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
    # "... PrivateLink is experiencing delays ... in all regions" is in an intermediate update
    # only; scope statements are taken from the final account -> unspecified
    r = raw.loc["route53|1729796460"]
    assert r.regions == "" and r.location_source == "none" and r.scope == "unspecified"


# ---------------------------------------------------------------- review findings (real events)


def test_unrelated_range_does_not_replace_main_onset(built):
    # "Beginning at 11:10 AM PDT ... Between 2:00 PM and 2:50 PM PDT, we also experienced an
    #  unrelated issue ... As of 8:37 PM PDT, we observed recovery of the underlying subsystem"
    raw, _ = built
    r = raw.loc["ec2-us-east-1|1695930360"]
    assert r.start_time == T("2023-09-28 18:10")
    assert r.end_time == r.last_notification and r.time_source == "text+notification"
    assert "unrelated_range_ignored" in r.time_flags and "end_not_stated" in r.time_flags


def test_recurrence_envelope(built):
    raw, _ = built
    r = raw.loc["sso-us-east-1|1658178914"]
    assert (r.start_time, r.end_time) == (T("2022-07-18 19:35"), T("2022-07-18 23:38"))


def test_onset_and_cessation_phrases(built):
    raw, _ = built
    r = raw.loc["route53resolver-us-west-2|1693755712"]  # "... logs from 5:30 AM PDT are not being delivered"
    assert r.start_time == T("2023-09-03 12:30")
    r = raw.loc["internetconnectivity-ap-southeast-2|1720660759"]  # "reverted ending impact at 7:01 PM PDT"
    assert r.end_time == T("2024-07-11 02:01") and r.start_time == r.first_notification
    assert r.time_source == "notification+text"


def test_workaround_endpoint_region_ignored(built):
    # "as a workaround ... alternate endpoint (such as 'us-east-2.console.aws.amazon.com')"
    raw, _ = built
    r = raw.loc["management-console|1729626532"]
    assert r.regions == "eu-central-2" and r.scope == "unspecified"


def test_explicit_region_list_added_to_regional_key(built):
    # "in the US-WEST-2, US-EAST-2 & US-EAST-1 Region experienced elevated error rates"
    raw, _ = built
    r = raw.loc["bedrock-us-west-2|1739401869"]
    assert r.regions == "us-east-1;us-east-2;us-west-2" and r.scope == "multi_region"
    assert r.location_source == "text"
    assert (r.start_time, r.end_time) == (T("2025-02-12 21:34"), T("2025-02-12 23:06"))


# ---------------------------------------------------------------- phase 2: severity, precision, impacts


def test_severity_and_precision(built):
    raw, df = built
    r = raw.loc["multipleservices-us-east-1|1722379253"]  # status "2"
    assert (r.severity_raw, r.severity) == ("2", "degraded")
    assert r.start_precision_min == 1 and pd.isna(r.end_precision_min)  # end = last notification


def test_impacts_use_impacted_services(built):
    raw, df = built
    imp = schema.conform(ac.impacts(df, dict(zip(raw.index, raw["_impacted"]))), schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, df) == []
    rows = imp[imp.incident_id == "apigateway-eu-west-1|1652721211"].set_index("service")
    assert set(rows.index) == {"apigateway", "cognito", "certificatemanager", "servicecatalog", "appsync", "fis",
                               "eks", "sagemaker"}
    assert set(rows.region) == {"eu-west-1"} and set(rows.evidence) == {"service_id"}
    # per-service level from impacted_services "max"
    assert rows.loc["cognito", "severity_raw"] == "1"
    k = imp[imp.incident_id == "multipleservices-us-east-1|1722379253"].set_index("service")
    assert k.loc["multipleservices", "severity"] == "degraded" and k.loc["kinesis", "region"] == "us-east-1"
    assert k.loc["iam", "region"] == ""  # global service in the impacted list
    b = imp[imp.incident_id == "bedrock-us-west-2|1739401869"]
    assert sorted(map(tuple, b[["service", "region", "evidence"]].values.tolist())) == [
        ("bedrock", "us-east-1", "text"), ("bedrock", "us-east-2", "text"), ("bedrock", "us-west-2", "service_id"),
        ("qbusiness", "us-west-2", "service_id")]
