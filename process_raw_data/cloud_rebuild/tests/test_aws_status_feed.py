"""Tests for the AWS status feed source and the shared AWS time parsing.

Fixture: tests/fixtures/aws_status_feed/entries.jsonl holds real entries (one row per
distinct entry content, as produced by aws_status_feed.load_entries) for a few incidents.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from cloud_rebuild import schema
from cloud_rebuild.sources import aws_common as ac
from cloud_rebuild.sources import aws_status_feed as feed

FIX = Path(__file__).parent / "fixtures" / "aws_status_feed" / "entries.jsonl"
UTC = timezone.utc


def T(s):
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture(scope="module")
def built():
    rows = [json.loads(line) for line in FIX.read_text().splitlines()]
    e = pd.DataFrame(rows)
    for c in ("first_seen", "last_seen"):
        e[c] = pd.to_datetime(e[c], utc=True)
    df = schema.conform(feed.build(e))
    assert schema.validate(df) == []
    return df.set_index("incident_id")


# ---------------------------------------------------------------- time zones / anchoring


def test_pst_pdt_are_behind_utc():
    # 2:04 PM PST on the day of date=2017-12-01 20:00 UTC (12:00 PST) -> 22:04 UTC
    date = datetime(2017, 12, 1, 20, 0, tzinfo=UTC)
    (t, off), = feed.anchor_updates(date, ["2:04 PM PST"])[0]
    assert t == datetime(2017, 12, 1, 22, 4, tzinfo=UTC) and off == -8
    (t, off), = feed.anchor_updates(datetime(2019, 8, 23, 4, 15, tzinfo=UTC), ["9:18 PM PDT"])[0]
    assert t == datetime(2019, 8, 23, 4, 18, tzinfo=UTC)  # 9:18 PM PDT on Aug 22


def test_updates_cross_midnight_and_explicit_dates():
    date = datetime(2020, 1, 23, 1, 33, tzinfo=UTC)  # Jan 22 5:33 PM PST
    out, flags = feed.anchor_updates(date, ["5:33 PM PST", "11:50 PM PST", "12:22 AM PST", "Jan 23, 2:00 AM PST"])
    assert [t for t, _ in out] == [
        datetime(2020, 1, 23, 1, 33, tzinfo=UTC), datetime(2020, 1, 23, 7, 50, tzinfo=UTC),
        datetime(2020, 1, 23, 8, 22, tzinfo=UTC), datetime(2020, 1, 23, 10, 0, tzinfo=UTC)]
    assert flags == []


def test_explicit_date_year_nearest_to_reference():
    # A "Dec 31" stamp right after New Year belongs to the previous year.
    date = datetime(2019, 1, 1, 9, 0, tzinfo=UTC)
    (t, _), = feed.anchor_updates(date, ["Dec 31, 11:58 PM PST"])[0]
    assert t == datetime(2019, 1, 1, 7, 58, tzinfo=UTC)


def test_range_anchored_before_update():
    upd = datetime(2016, 11, 11, 0, 5, tzinfo=UTC)  # 4:05 PM PST
    tt = ac.times_from_updates([(upd, -8, "Between 3:23 PM and 3:51 PM PST we experienced ...")])
    assert (tt.start, tt.end) == (datetime(2016, 11, 10, 23, 23, tzinfo=UTC), datetime(2016, 11, 10, 23, 51, tzinfo=UTC))


def test_range_crossing_midnight_without_dates():
    upd = datetime(2020, 1, 23, 8, 22, tzinfo=UTC)  # Jan 23 12:22 AM PST
    tt = ac.times_from_updates([(upd, -8, "Between 4:10 PM and 11:40 PM PST, we experienced ...")])
    assert tt.start == datetime(2020, 1, 23, 0, 10, tzinfo=UTC) and tt.end == datetime(2020, 1, 23, 7, 40, tzinfo=UTC)


def test_range_with_dates_and_other_zones():
    upd = datetime(2019, 8, 23, 13, 19, tzinfo=UTC)
    tt = ac.times_from_updates([(upd, -7, "Between August 22 8:36 PM and August 23 6:05 AM PDT, some RDS ...")])
    assert tt.start == datetime(2019, 8, 23, 3, 36, tzinfo=UTC) and tt.end == datetime(2019, 8, 23, 13, 5, tzinfo=UTC)
    tt = ac.times_from_updates([(datetime(2018, 11, 22, 1, 0, tzinfo=UTC), -8,
                                 "Between 8:19 AM and 9:43 AM KST, EC2 instances experienced DNS resolution issues")])
    assert tt.start == datetime(2018, 11, 21, 23, 19, tzinfo=UTC) and tt.end == datetime(2018, 11, 22, 0, 43, tzinfo=UTC)
    tt = ac.times_from_updates([(datetime(2021, 6, 18, 9, 36, tzinfo=UTC), -7,
                                 "Beginning at 12:58 PM UTC+8, we experienced ... by 03:58 PM UTC+8, recovered.")])
    assert tt.start == datetime(2021, 6, 18, 4, 58, tzinfo=UTC) and tt.end == datetime(2021, 6, 18, 7, 58, tzinfo=UTC)


def test_missing_meridiem_and_zone_are_flagged():
    upd = datetime(2017, 3, 1, 0, 1, tzinfo=UTC)  # Feb 28 4:01 PM PST
    tt = ac.times_from_updates([(upd, -8, "Between 9:37 AM and 3:48 PST, we experienced elevated error rates")])
    assert tt.start == datetime(2017, 2, 28, 17, 37, tzinfo=UTC) and tt.end == datetime(2017, 2, 28, 23, 48, tzinfo=UTC)
    assert "meridiem_inferred" in tt.flags
    tt = ac.times_from_updates([(upd, -8, "Between 11:23 and 2:05 PM PST we experienced")])
    assert tt.start == datetime(2017, 2, 28, 19, 23, tzinfo=UTC)  # 11:23 AM, not PM
    tt = ac.times_from_updates([(upd, -8, "Between 9:37 AM and 3:04 PM we experienced")])
    assert "zone_assumed" in tt.flags and tt.end == datetime(2017, 2, 28, 23, 4, tzinfo=UTC)


def test_end_before_start_is_not_patched():
    upd = datetime(2021, 4, 13, 15, 17, tzinfo=UTC)
    tt = ac.TextTimes(datetime(2021, 4, 13, 14, 0, tzinfo=UTC), datetime(2021, 4, 13, 2, 0, tzinfo=UTC), "range")
    start, end, src, flags = ac.finish_times(tt, upd - timedelta(hours=3), upd)
    assert src == "notification" and "text_end_before_start" in flags and end >= start


def test_long_duration_flagged():
    first, last = datetime(2017, 7, 5, tzinfo=UTC), datetime(2017, 7, 20, tzinfo=UTC)
    tt = ac.TextTimes(first, last, "range")
    assert "duration_gt_7d" in ac.finish_times(tt, first, last)[3]


# ---------------------------------------------------------------- regions


def test_regions():
    assert ac.service_region("ec2-us-east-1") == "us-east-1"
    assert ac.service_region("management-console-us-gov-east-1") == "us-gov-east-1"
    assert ac.service_region("s3-us-standard") == "us-east-1"
    assert ac.service_region("cloudfront") == ""
    assert ac.text_regions("in the US-EAST-1 Region; see https://us-west-2.console.aws.amazon.com/") == ["us-east-1"]
    assert ac.text_regions("ME-SOUTH-1, EU-SOUTH-1 and cognito-eu-west-1") == ["eu-south-1", "me-south-1"]


# ---------------------------------------------------------------- end to end on real entries


def test_tokyo_rds_2019(built):
    r = built.loc["rds-ap-northeast-1|1566537770"]
    assert r.start_time == T("2019-08-23 03:36") and r.end_time == T("2019-08-23 13:05")
    assert r.time_source == "text" and r.regions == "ap-northeast-1" and r.location_source == "service_id"
    assert r.location_raw == "Tokyo" and r.scope == "regional"
    assert r.first_notification == T("2019-08-23 05:22")


def test_duplicate_entries_are_merged(built):
    # backup-eu-central-1: three entries (dates 1570493040 / 1570579440 / 1570579500), one incident.
    b = built[built.service_id == "backup-eu-central-1"]
    assert len(b) == 1
    r = b.iloc[0]
    assert r.start_time == T("2019-10-08 00:04") and r.end_time == T("2019-10-08 04:17")
    assert "merged_entries_with_different_date" in r.time_flags
    # first-update stamp edited from 10:22 to 10:21 AM PST between versions
    assert (built.service_id == "ec2-us-west-2").sum() == 1
    # two current entries 2 min apart with the same first text, one later dropped
    assert (built.service_id == "internetconnectivity-us-gov-west-1").sum() == 1
    # current entry re-dated when moved to the archive
    assert (built.service_id == "ec2-us-east-1").sum() == 1


def test_final_version_used(built):
    r = built.loc["ec2-us-west-2|1519928509"]
    assert r.title == "[RESOLVED] Increased Launch Error Rates"
    assert r.last_notification == T("2018-03-01 19:30") and r.first_notification == T("2018-03-01 18:21")
    assert r.first_seen == T("2018-03-01 19:00:01") and r.last_seen == T("2019-03-13 07:00:01")
    assert r.time_source == "notification" and "no_time_in_text" in r.time_flags


def test_multi_day_range(built):
    r = built.loc["codedeploy-us-east-1|1499288867"]
    assert r.start_time == T("2017-06-30 21:20") and r.end_time == T("2017-07-06 04:00")


def test_from_to_range_and_start_only(built):
    r = built.loc["elasticsearch-us-east-1|1614293418"]  # "From 4:06 AM to 5:15 PM PST"
    assert r.start_time == T("2021-02-25 12:06") and r.end_time == T("2021-02-26 01:15")
    r = built.loc["ec2-ap-east-1|1623995010"]  # "Beginning at 12:58 PM UTC+8 ... 03:58 PM UTC+8"
    assert r.start_time == T("2021-06-18 04:58") and r.end_time == T("2021-06-18 07:58")


def test_global_services(built):
    r = built.loc["chime|1502160714"]
    assert (r.regions, r.location_source, r.scope) == ("", "none", "unspecified")
    r = built.loc["iam|1599168415"]  # "affecting IAM globally"
    assert r.regions == "" and r.scope == "global"
    r = built.loc["management-console|1556210754"]  # region only in text, URL ignored
    assert r.regions == "us-east-1" and r.location_source == "text" and r.scope == "unspecified"


def test_several_posts_flag(built):
    r = built.loc["workdocs-us-west-2|1502691286"]
    assert "several_posts_in_description" in r.time_flags


def test_description_keeps_update_times(built):
    d = built.loc["rds-ap-northeast-1|1566537770"].description
    assert d.startswith("10:22 PM PDT ") and "\nAug 23, 6:19 AM PDT " in d and "<" not in d
