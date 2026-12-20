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

FIXDIR = Path(__file__).parent / "fixtures" / "aws_status_feed"
# entries.jsonl: all versions of a few incidents; entries_review.jsonl: latest version of the
# incidents named in the code review (plus all three Kinesis 2020-11 entries);
# entries_review2.jsonl: latest version of the incidents named in the data review.
FIXES = [FIXDIR / "entries.jsonl", FIXDIR / "entries_review.jsonl", FIXDIR / "entries_review2.jsonl"]
UTC = timezone.utc


def T(s):
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture(scope="module")
def built():
    rows = [json.loads(line) for f in FIXES for line in f.read_text().splitlines()]
    e = pd.DataFrame(rows)
    for c in ("first_seen", "last_seen"):
        e[c] = pd.to_datetime(e[c], utc=True)
    stats = {}
    df = schema.conform(feed.build(e, stats))
    assert schema.validate(df) == []
    df = df.set_index("incident_id")
    df.attrs["stats"] = stats
    return df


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
                                 "Beginning at 12:58 PM UTC+8, we experienced errors. By 03:58 PM UTC+8, all volumes had fully recovered.")])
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


def test_clause_roles():
    ref = datetime(2021, 8, 31, 23, 2, tzinfo=UTC)
    ev = ac.evidence("Beginning at 2:52 PM PDT, we experienced issues. Connectivity was restored at 3:22 PM PDT, "
                     "at which point the vast majority of database instances recovered.", ref, -7)
    assert ev.onsets == [(datetime(2021, 8, 31, 21, 52, tzinfo=UTC), 1)] and ev.cessations == []
    ev = ac.evidence("By 6:03 AM PDT, API error rates had returned to normal levels, but some Auto Scaling "
                     "workflows continued to see delays until 6:35 AM PDT.", ref, -7)
    assert ev.cessations == []
    assert ac.evidence("We will provide another update by 3:15 PM PDT.", ref, -7).cessations == []
    ev = ac.evidence("Recovery for scaling latency occurred at 1:15 PM PDT, and recovery for provisioning "
                     "latency occurred at 3:35 PM PDT.", ref, -7)
    assert max(ev.cessations)[0] == datetime(2021, 8, 31, 22, 35, tzinfo=UTC) and ev.onsets == []
    ev = ac.evidence("Beginning at 11:10 AM PDT, we began experiencing errors in use1-az2. Between 2:00 PM and "
                     "2:50 PM PDT, we also experienced an unrelated issue in use1-az1.", ref, -7)
    assert ev.ranges == [] and "unrelated_range_ignored" in ev.flags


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
    # "Beginning at 12:58 PM UTC+8 ... by 03:58 PM UTC+8, the vast majority ... recovered": a
    # partial-recovery milestone, so the end is the last notification, flagged.
    r = built.loc["ec2-ap-east-1|1623995010"]
    assert r.start_time == T("2021-06-18 04:58") and r.end_time == r.last_notification
    assert r.time_source == "text+notification" and "end_not_stated" in r.time_flags


def test_global_services(built):
    r = built.loc["chime|1502160714"]
    assert (r.regions, r.location_source, r.scope) == ("", "none", "unspecified")
    r = built.loc["iam|1599168415"]  # resolution: "... affecting IAM globally"
    assert r.regions == "" and r.scope == "global"
    r = built.loc["management-console|1556210754"]  # region only in text, URL ignored
    assert r.regions == "us-east-1" and r.location_source == "text" and r.scope == "unspecified"


# ---------------------------------------------------------------- review findings (real entries)


def test_multi_post_entry_split(built):
    # workdocs-us-west-2 2017-08: one entry, two <h4> posts with their own updates and resolution.
    a, b = built.loc["workdocs-us-west-2|1502691286#p1"], built.loc["workdocs-us-west-2|1502691286#p2"]
    assert a.title == "[RESOLVED] Increased Error Rates" and b.title == "[RESOLVED] Increased Latency"
    assert (a.start_time, a.end_time) == (T("2017-08-13 17:54"), T("2017-08-13 20:35"))
    assert (b.start_time, b.end_time) == (T("2017-08-14 03:33"), T("2017-08-14 09:24"))
    assert a.first_notification == T("2017-08-13 19:30") and b.first_notification == T("2017-08-14 06:14")
    assert "Increased Latency" not in a.description and "Increased Error Rates" not in b.description
    assert "workdocs-us-west-2|1502691286" not in built.index


def test_follow_up_post_is_not_an_incident(built):
    # "[RESOLVED] Additional Information" (Nov 28) only links the Kinesis PES of Nov 25.
    assert "kinesis-us-east-1|1606310100" not in built.index
    r = built.loc["kinesis-us-east-1|1606314960"]
    assert built.attrs["stats"]["follow_ups_attached"] == ["kinesis-us-east-1|1606310100 -> kinesis-us-east-1|1606314960"]
    assert (r.start_time, r.end_time) == (T("2020-11-25 13:15"), T("2020-11-26 07:10"))
    assert r.title == "[RESOLVED] Increased API Error Rates" and "has_follow_up_post" in r.time_flags
    assert "Between 5:15 AM and 11:10 PM PST" in r.description and "share more information" in r.description


def test_labelled_onset_and_recurrence_envelope(built):
    # "Beginning at 12:35 PM PDT ... At 3:41 PM PDT, error rates had returned to normal ...
    #  Between 4:12 PM and 4:38 PM PDT, we experienced an increase in error rates once again"
    r = built.loc["sso-us-east-1|1658178914"]
    assert (r.start_time, r.end_time) == (T("2022-07-18 19:35"), T("2022-07-18 23:38"))
    assert "recurrence_envelope" in r.time_flags and r.time_source == "text"


def test_partial_recovery_does_not_end_incident(built):
    # "By 12:30 PM, the majority of the impaired WorkSpaces had been recovered ... We continue to work"
    r = built.loc["workspaces-us-east-1|1567259752"]
    assert r.start_time == T("2019-08-31 13:15") and r.end_time == r.last_notification == T("2019-08-31 21:02")
    assert "end_not_stated" in r.time_flags
    # "By 11:55 AM, 1% of instances in the affected AZ were still experiencing connectivity issues"
    r = built.loc["rds-us-east-1|1567260966"]
    assert r.start_time == T("2019-08-31 12:40") and r.end_time == r.last_notification


def test_full_recovery_clause_ends_incident(built):
    # "At 2:45 PM, some ... began to see recovery and by 3:35 PM, all affected ... had fully recovered"
    r = built.loc["elb-us-west-2|1630435612"]
    assert (r.start_time, r.end_time) == (T("2021-08-31 17:58"), T("2021-08-31 22:35")) and r.time_source == "text"


def test_workaround_and_cause_regions_ignored(built):
    # "to access the US-WEST-2 console, try https://us-west-2.console..." -> only US-EAST-1
    r = built.loc["management-console|1638894176"]
    assert r.regions == "us-east-1" and r.scope == "unspecified"
    # CloudFront "... due to the ACM issue in US-EAST-1": the cause's region, not CloudFront's
    r = built.loc["cloudfront|1625000294"]
    assert (r.regions, r.location_source, r.scope) == ("", "none", "unspecified")
    # IAM "potential impact in multiple regions" in early notices only
    r = built.loc["iam|1591943413"]
    assert (r.regions, r.scope) == ("", "unspecified")


def test_explicit_scope_overrides_regional_key(built):
    r = built.loc["certificatemanager-us-east-1|1580774436"]  # "delays in issuance ... globally"
    assert r.regions == "us-east-1" and r.scope == "global"
    r = built.loc["elasticbeanstalk-us-east-1|1640158400"]  # "impacted ... in multiple regions"
    assert r.scope == "multi_region"
    r = built.loc["iam|1629996723"]  # region list in the resolution
    assert r.regions == "af-south-1;ap-east-1;eu-south-1;me-south-1" and r.scope == "multi_region"
def test_description_keeps_update_times(built):
    d = built.loc["rds-ap-northeast-1|1566537770"].description
    assert d.startswith("10:22 PM PDT ") and "\nAug 23, 6:19 AM PDT " in d and "<" not in d


# ---------------------------------------------------------------- data review findings (real entries)


def test_zone_wrong_for_date_is_corrected(built):
    # "3:53 PM PST Between 9:37 AM and 2:55 PM PDT" on 2017-02-28: PDT is not in force in
    # February, the stamp's PST is -> 17:37Z like every other row of the S3 event.
    r = built.loc["lightsail-us-east-1|1488312216"]
    assert r.start_time == T("2017-02-28 17:37") and r.end_time == T("2017-02-28 22:55")
    assert "zone_corrected" in r.time_flags
    assert "zone_corrected" in built.loc["workmail-us-west-2|1481674681"].time_flags
    assert "zone_corrected" not in built.loc["rds-ap-northeast-1|1566537770"].time_flags


def test_zone_mismatch_without_valid_stamp_is_flagged():
    # PDT in February and the update itself also in PDT: nothing valid to fall back to.
    upd = datetime(2017, 3, 1, 0, 0, tzinfo=UTC)
    tt = ac.times_from_updates([(upd, -7, "Between 9:37 AM and 2:55 PM PDT we experienced errors")])
    assert "zone_mismatch" in tt.flags and tt.start == datetime(2017, 2, 28, 16, 37, tzinfo=UTC)
    assert ac.pacific_valid(-8, datetime(2017, 2, 28, tzinfo=UTC)) and ac.pacific_valid(-7, datetime(2017, 7, 1, tzinfo=UTC))


def test_removed_from_feed(built):
    # Seen in one snapshot only / gone after 18 h; posts normally stay ~370-400 days.
    assert "removed_from_feed" in built.loc["ecr-us-east-2|1538769188"].time_flags
    assert "removed_from_feed" in built.loc["elasticcontainerservice-us-west-2|1512607291"].time_flags
    # left at the normal time / at the 2022-04-26 archive cut / at the end of the snapshots
    for k in ("rds-ap-northeast-1|1566537770", "codedeploy-us-east-1|1499288867", "sso-us-east-1|1658178914"):
        assert "removed_from_feed" not in built.loc[k].time_flags


def test_informational_post(built):
    # "Further information regarding DNS resolution": "On October 22, 2019, we detected and then
    # mitigated a DDoS ..." posted on Oct 24 as a single update.
    assert "informational_post" in built.loc["route53|1571877848"].time_flags
    # single-update retroactive report with its own impact window is an incident
    r = built.loc["transfer-us-east-1|1614879450"]
    assert "informational_post" not in r.time_flags and r.start_time == T("2021-03-04 11:34")


# ---------------------------------------------------------------- phase 2: severity, precision, impacts


def test_severity_is_peak_level(built):
    # iam|1599168415: archive "2", current entries "1" then "0" when resolved -> peak 2 = degraded
    r = built.loc["iam|1599168415"]
    assert (r.severity_raw, r.severity) == ("2", "degraded")
    r = built.loc["rds-ap-northeast-1|1566537770"]  # current 1 -> 0, archive 1
    assert (r.severity_raw, r.severity) == ("1", "informational")
    assert ac.severity("3") == "outage" and ac.severity("0") == "" and ac.severity("") == ""


def test_precision(built):
    r = built.loc["rds-ap-northeast-1|1566537770"]  # range stated to the minute
    assert (r.start_precision_min, r.end_precision_min) == (1, 1)
    r = built.loc["ec2-us-west-2|1519928509"]  # first/last notification fallback
    assert pd.isna(r.start_precision_min) and pd.isna(r.end_precision_min)
    r = built.loc["workspaces-us-east-1|1567259752"]  # onset stated, end = last notification
    assert r.start_precision_min == 1 and pd.isna(r.end_precision_min)
    tt = ac.times_from_updates([(datetime(2017, 3, 1, 0, 1, tzinfo=UTC), -8,
                                 "Between 9 AM and 3:48 PM PST, we experienced elevated error rates")])
    assert (tt.start_prec, tt.end_prec) == (60, 1)


def test_impacts(built):
    inc = built.reset_index()
    imp = schema.conform(ac.impacts(inc), schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, inc) == []
    rows = imp[imp.incident_id == "rds-ap-northeast-1|1566537770"]
    assert rows[["service", "region", "evidence", "severity"]].values.tolist() == [["rds", "ap-northeast-1", "service_id", "informational"]]
    assert (rows.start_time.iloc[0], rows.end_time.iloc[0]) == (T("2019-08-23 03:36"), T("2019-08-23 13:05"))
    rows = imp[imp.incident_id == "iam|1629996723"]  # global service, regions listed in the text
    assert sorted(rows.region) == ["", "af-south-1", "ap-east-1", "eu-south-1", "me-south-1"]
    assert set(rows.loc[rows.region != "", "evidence"]) == {"text"}
    rows = imp[imp.incident_id == "s3-us-standard|1488310593"]
    assert rows[["service", "region"]].values.tolist() == [["s3", "us-east-1"]]
