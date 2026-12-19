"""Tests for the GCP status feed source (fixtures: trimmed real json-feed.html versions)."""

import copy
import json
from pathlib import Path

import pandas as pd
import pytest

from cloud_rebuild import schema
from cloud_rebuild.sources import gcp_common as gc
from cloud_rebuild.sources import gcp_status_feed as g

FIX = Path(__file__).parent / "fixtures" / "gcp_status_feed"


def doc(name):
    d = json.loads((FIX / f"{name}.json").read_text())
    return d["first_seen"], d["last_seen"], d["records"]


ALL = ["v1_old_first", "v2_old_final", "v3_old_last", "v4_last_old_format",
       "v5_first_new_format", "v6_new_2022", "v7_new_2023"]


@pytest.fixture(scope="module")
def df():
    return g.build_from_docs([doc(n) for n in ALL]).set_index("incident_id", drop=False)


def ts(s):
    return pd.Timestamp(s, tz="UTC")


# --- times -----------------------------------------------------------------------------

def test_to_utc_offsets():
    assert gc.to_utc("2018-07-17T19:17:46Z") == ts("2018-07-17 19:17:46")
    assert gc.to_utc("2021-04-20T12:00:00+00:00") == ts("2021-04-20 12:00:00")
    assert gc.to_utc("2018-07-17T12:17:46-07:00") == ts("2018-07-17 19:17:46")
    assert pd.isna(gc.to_utc(None)) and pd.isna(gc.to_utc(""))
    with pytest.raises(ValueError):
        gc.to_utc("2018-07-17T19:17:46")  # no offset: never guess


def test_schema_valid(df):
    out = schema.conform(df.reset_index(drop=True))
    assert schema.validate(out) == []
    assert len(df) == 7


# --- merging versions ------------------------------------------------------------------

def test_latest_version_wins_and_seen_range(df):
    r = df.loc["cloud-networking/18012"]
    # v1 had begin 19:34:46 and no end; final version (v2/v3) has 19:17:46 - 19:55:01
    assert r.start_time == ts("2018-07-17 19:17:46")
    assert r.end_time == ts("2018-07-17 19:55:01")
    assert r.first_seen == ts("2018-07-17 20:00:01")      # first snapshot of v1
    assert r.last_seen == ts("2019-07-18 00:00:01")       # last snapshot of v3
    assert r.first_notification == ts("2018-07-17 19:34:48")  # 'created'
    assert r.time_source == "feed" and r.time_flags == ""
    assert r.title.startswith("The issue with Google Cloud Global Loadbalancers")


def test_description_oldest_first(df):
    d = df.loc["cloud-networking/18012"].description
    stamps = [ln[1:17] for ln in d.split("\n") if ln.startswith("[20")]
    assert stamps == sorted(stamps) and stamps[0] == "2018-07-17 19:34"


def test_only_first_version_no_end_and_removed():
    out = g.build_from_docs([doc("v1_old_first"), doc("v7_new_2023")]).set_index("incident_id")
    r = out.loc["cloud-networking/18012"]
    assert pd.isna(r.end_time)
    assert set(r.time_flags.split(";")) == {"no_end", "removed_from_feed"}


def test_end_before_start_is_not_fixed():
    f, l, recs = doc("v2_old_final")
    rec = copy.deepcopy(recs[0])
    rec["end"] = "2018-07-17T07:55:01Z"
    out = g.build_from_docs([(f, l, [rec])])
    assert pd.isna(out.end_time[0]) and "end_before_start" in out.time_flags[0]


# --- keys across the 2021 format switch ---------------------------------------------

def test_old_number_not_unique_without_service():
    _, _, recs = doc("v4_last_old_format")
    assert [gc.incident_key(r) for r in recs] == ["zall/20013", "cloud-sql/20006"]


def test_era_link_keeps_old_key(df):
    r = df.loc["zall/20013"]
    assert "cFXPsFUnUELR8U2bQeGz" not in df.index
    assert r.start_time == ts("2020-12-14 12:07:00") and r.end_time == ts("2020-12-14 14:23:42")
    assert r.first_seen == ts("2021-04-09 00:02:01")    # old-format version
    assert r.last_seen == ts("2021-04-20 06:02:01")     # new-format version


# --- locations ---------------------------------------------------------------------------

def test_feed_field_single_region(df):
    r = df.loc["fmEL9i2fArADKawkZAa2"]
    assert (r.regions, r.scope, r.location_source, r.location_raw) == (
        "europe-west2", "regional", "feed_field", "London (europe-west2)")


def test_feed_field_global_plus_region(df):
    r = df.loc["dS9ps52MUnxQfyDGPfkY"]
    assert (r.regions, r.scope, r.location_source) == ("europe-west9", "global", "feed_field")


def test_feed_field_multi_region_location(df):
    r = df.loc["VyXTBnEn61WzRiTBw3AA"]
    assert (r.regions, r.scope) == ("nam8;us-west1", "multi_region")


def test_empty_feed_fields_fall_back_to_text_global_title(df):
    r = df.loc["6PM5mNd43NbMqjCZ5REh"]  # fields present but [] ; title 'Global: ...'
    assert (r.regions, r.scope, r.location_source) == ("", "global", "text")


def test_text_zone_maps_to_region(df):
    r = df.loc["cloud-sql/20006"]  # 'Cloud SQL instances in europe-west2-a may be unreachable'
    assert (r.regions, r.scope, r.location_source, r.location_raw) == (
        "europe-west2", "regional", "text", "europe-west2-a")


def test_no_location_is_unspecified(df):
    r = df.loc["zall/20013"]
    assert (r.regions, r.scope, r.location_source) == ("", "unspecified", "none")


def test_pull_used_when_feed_lacks_fields():
    pull = {"jM6nNd971RMAcuufDBee": [{"id": "europe-west2", "title": "London (europe-west2)"}]}
    out = g.build_from_docs([doc("v4_last_old_format"), doc("v5_first_new_format")], pull)
    r = out.set_index("incident_id").loc["cloud-sql/20006"]
    assert (r.regions, r.location_source) == ("europe-west2", "feed_field")
    assert "location_from_pull" in r.time_flags


def test_text_regions_rules():
    regs, raw = gc.text_regions("errors in us-central1-f and us-east1, not us-central or australia-southest1")
    assert regs == ["us-central1", "us-east1"] and raw == ["us-central1-f", "us-east1"]
    loc = gc.text_location("Issue in us-west1 and europe-west4", "workaround: use asia-east1")
    assert (loc["regions"], loc["scope"]) == ("europe-west4;us-west1", "multi_region")
    loc = gc.text_location("Issue with BigQuery", "The issue in asia-east1 is resolved")
    assert (loc["regions"], loc["scope"]) == ("asia-east1", "regional")


def test_classify_locations():
    c = gc.classify_locations([{"id": "global", "title": "Global"}])
    assert (c["regions"], c["scope"]) == ("", "global")
    c = gc.classify_locations([{"id": "us", "title": "Multi-region: us"}])
    assert (c["regions"], c["scope"]) == ("us", "multi_region")
    c = gc.classify_locations([{"id": "us-east5-c", "title": "us-east5-c"}])
    assert (c["regions"], c["scope"]) == ("us-east5", "regional")


def test_pull_location_strings_parse():
    assert gc.feed_locations({"currently_affected_locations": "[]", "previously_affected_locations": ""}) == []
    assert gc.feed_locations({"updates": [{"text": "x"}]}) is None
    locs = gc.feed_locations({"currently_affected_locations": "[{'title': 'Global', 'id': 'global'}]"})
    assert locs == [{"title": "Global", "id": "global"}]


# --- impact window stated in the text -------------------------------------------------

def test_text_window_differs_flag(df):
    # report: 'On Monday 14 December, 2020 from 03:46 to 04:33 US/Pacific' vs feed 12:07-14:23 UTC
    assert "text_window_differs" in df.loc["zall/20013"].time_flags
    assert df.loc["zall/20013"].start_time == ts("2020-12-14 12:07:00")  # feed times are kept
    # report 'from 12:17 to 12:49 PDT' vs feed 19:17:46-19:55:01: within 30 min
    assert "text_window_differs" not in df.loc["cloud-networking/18012"].time_flags


def test_text_window_from_fixture_records():
    _, _, recs = doc("v5_first_new_format")
    s, e, form, _ = gc.text_window(next(r for r in recs if r["id"] == "cFXPsFUnUELR8U2bQeGz"))
    assert (s, e, form) == (ts("2020-12-14 11:46"), ts("2020-12-14 12:33"), "on_date_from_to")
    _, _, recs = doc("v3_old_last")
    s, e, _, _ = gc.text_window(recs[0])
    assert (s, e) == (ts("2018-07-17 19:17"), ts("2018-07-17 19:49"))  # PDT = UTC-7


@pytest.mark.parametrize("text,expected", [
    # report header zone, DST-aware US/Pacific (May = PDT)
    ("(All Times US/Pacific)\n**Incident Start:** 24 May 2022 18:04\n**Incident End:** 25 May 2022 12:19",
     ("2022-05-25 01:04", "2022-05-25 19:19")),
    # US/Pacific in December = PST
    ("(All Times US/Pacific)\nIncident Start: 4 December, 2024 14:30\nIncident End: 4 December, 2024 17:55",
     ("2024-12-04 22:30", "2024-12-05 01:55")),
    # inline abbreviation has its fixed meaning, 'at', abbreviated month
    ("**Incident Start:** 15 Dec 2022 at 18:30 PST\n**Incident End:** 20 Dec 2022 at 09:54 PST",
     ("2022-12-16 02:30", "2022-12-20 17:54")),
    ("On Wednesday 16 May 2018 from 18:43 to 19:41 PDT, traffic was lost", ("2018-05-17 01:43", "2018-05-17 02:41")),
    ("On 7 February 2024, between 02:21 and 02:46 US/Pacific, customers", ("2024-02-07 10:21", "2024-02-07 10:46")),
    ("On Friday, July 26, 2024, from 9:41 to 11:55 US/Pacific, PD", ("2024-07-26 16:41", "2024-07-26 18:55")),
    ("On 2020-06-29 from 07:47 to 10:50 US/Pacific", ("2020-06-29 14:47", "2020-06-29 17:50")),
    # not parsed: no zone, several windows, crosses midnight with one date, no year
    ("Incident Start: 24 May 2022 18:04\nIncident End: 25 May 2022 12:19", None),
    ("On Thursday 24 October, 2019 from 10:00 to 11:00 US/Pacific and again from 12:00 to 13:00", None),
    ("On Tuesday 3 March 2020 from 23:10 to 01:20 PST", None),
    ("On Thursday March 31st, between 08:30 and 15:54 US/Pacific time", None),
    ("Cloud NAT experienced failures from 19:51 to 20:00.", None),
])
def test_window_in_text(text, expected):
    w = gc.window_in_text(text)
    if expected is None:
        assert w is None
    else:
        assert (w[0], w[1]) == (ts(expected[0]), ts(expected[1]))
