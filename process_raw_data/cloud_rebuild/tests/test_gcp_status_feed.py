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
    # fields present but [] ; title 'Global: ...'; report lists 'Regions/Zones: us-central, europe-west1, global'
    r = df.loc["6PM5mNd43NbMqjCZ5REh"]
    assert (r.regions, r.scope, r.location_source) == ("europe-west1", "global", "text")
    assert "global_from_title" in r.time_flags


def test_text_zone_maps_to_region(df):
    r = df.loc["cloud-sql/20006"]  # 'Cloud SQL instances in europe-west2-a may be unreachable'
    assert (r.regions, r.scope, r.location_source, r.location_raw) == (
        "europe-west2", "regional", "text", "europe-west2-a")


def test_no_location_is_unspecified(df):
    r = df.loc["cloud-networking/18012"]  # 'Global Loadbalancers' is a product name, not a scope
    assert (r.regions, r.scope, r.location_source) == ("", "unspecified", "none")


def test_global_outage_statement(df):
    # report: 'Google Cloud Platform and Google Workspace experienced a global outage ...'
    r = df.loc["zall/20013"]
    assert (r.regions, r.scope, r.location_source) == ("", "global", "text")
    assert "global_from_text" in r.time_flags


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
    # labelled 'Incident Start: 2020-12-14 03:45 / Incident End: 04:35' (US/Pacific) wins over the
    # summary sentence 'On Monday 14 December, 2020 from 03:46 to 04:33 US/Pacific'
    s, e, form, _ = gc.text_window(next(r for r in recs if r["id"] == "cFXPsFUnUELR8U2bQeGz"))
    assert (s, e, form) == (ts("2020-12-14 11:45"), ts("2020-12-14 12:35"), "incident_start_end")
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



# --- review fixes: real final records (tests/fixtures/gcp_status_feed/final_records.json) ----

FINAL = {}
for _f in ("final_records.json", "final_records_2.json", "final_records_3.json", "final_records_4.json"):
    FINAL |= json.loads((FIX / _f).read_text())


def final(*keys):
    """build_from_docs on the final versions of the given incidents (one doc per version)."""
    by_version = {}
    for k in keys:
        f = FINAL[k]
        by_version.setdefault(f["sha1"], (f["first_seen"], f["last_seen"], []))[2].append(f["record"])
    return g.build_from_docs(list(by_version.values())).set_index("incident_id", drop=False)


def rec(key):
    return FINAL[key]["record"]


def test_text_regions_skip_negated_mention():
    # 'Current estimated delays in the following regions: 2.3h us-west1, 1.8h us-east1.
    #  us-central1 should not be impacted.'  (google-stackdriver/21002, new id RD6r1Q...)
    r = final("google-stackdriver/21002").loc["RD6r1QSBrxeKUW58g4pC"]
    assert (r.regions, r.scope, r.location_source) == ("us-east1;us-west1", "multi_region", "text")


def test_text_regions_skip_outside_clause():
    # only mention: 'would not accept new tasks in regions outside us-central1 and europe-west1'
    r = final("appengine/18003").loc["appengine/18003"]
    assert (r.regions, r.scope, r.location_source) == ("", "unspecified", "none")


@pytest.mark.parametrize("text,expected", [
    ("The issue is resolved for all regions except europe-west1.", []),
    ("Workaround: move workloads to us-east1.", []),
    ("Customers in us-west1 are not affected.", []),
    ("We are not able to create instances in us-central1-a.", ["us-central1"]),
    ("Locations:\n* asia-east2\n* us-central1\nWe apologize.", ["asia-east2", "us-central1"]),
    ("Run: gcloud compute instances describe x --zone us-central1-a", []),
])
def test_impacted_regions(text, expected):
    assert gc.impacted_regions(text)[0] == expected


def test_merged_post_kept_as_source_record():
    out = final("eRgqHQLkbb87LA13Z9wB", "PtQCvMMdqsRLZLbdC11p")  # same doc, same products
    child, t = out.loc["eRgqHQLkbb87LA13Z9wB"], out.loc["PtQCvMMdqsRLZLbdC11p"]
    assert "merged_into:PtQCvMMdqsRLZLbdC11p" in child.time_flags.split(";")
    assert "merged_from:eRgqHQLkbb87LA13Z9wB" in t.time_flags.split(";")
    assert child.start_time == ts("2024-06-26 14:27:17") and t.start_time == ts("2024-06-25 18:58:00")
    assert gc.merged_into(rec("eRgqHQLkbb87LA13Z9wB")) == "PtQCvMMdqsRLZLbdC11p"
    assert gc.merged_into(rec("PtQCvMMdqsRLZLbdC11p")) is None


def test_merged_post_impacts_survive_in_event():
    ev, imp = final_events("eRgqHQLkbb87LA13Z9wB", "PtQCvMMdqsRLZLbdC11p")
    assert list(ev.incident_id) == ["PtQCvMMdqsRLZLbdC11p"]  # the merge target is the event
    child = imp[imp.source_id == "eRgqHQLkbb87LA13Z9wB"]
    assert len(child) >= 1 and set(child.incident_id) == {"PtQCvMMdqsRLZLbdC11p"}
    assert (child.start_time == ts("2024-06-26 14:27:17")).all()  # the post's own window
    assert ev.end_time[0] == ts("2024-06-28 19:22:00")


def test_merged_post_kept_when_target_missing():
    r = final("eRgqHQLkbb87LA13Z9wB").loc["eRgqHQLkbb87LA13Z9wB"]
    assert "merged_target_missing" in r.time_flags


def test_global_title_overrides_feed_region_list():
    # 'Global: High Memory Issues on GCE Windows VMs ...' with feed fields listing regions only
    r = final("pZF1y9HXi6LpyKDuCDf7").loc["pZF1y9HXi6LpyKDuCDf7"]
    assert r.scope == "global" and r.location_source == "feed_field"
    assert "us-central1" in r.regions.split(";")  # listed regions kept
    assert "global_from_title" in r.time_flags


def test_globally_statement_in_text():
    # 'approximately 1% of publish operations globally (15% publish operations in asia-northeast2)'
    r = final("cloud-pubsub/19001").loc["cloud-pubsub/19001"]
    assert r.scope == "global" and "global_from_text" in r.time_flags
    assert gc.global_assertion("Creations failing globally for some versions", "") == ""  # partial
    assert gc.global_assertion("Issue with Global Load Balancer", "") == ""  # product name


def test_text_window_ignores_product_bullet():
    # report bullet '* **Google Cloud Storage:** On Tuesday, 19 July 2022 between 07:18 and 08:54 US/Pacific'
    # must not be used; the labelled 'Incident Start: 2022-07-19 06:33 / End: 2022-07-20 21:20' is.
    f, l, recs = doc("v6_new_2022")
    r = next(x for x in recs if x["id"] == "fmEL9i2fArADKawkZAa2")
    s, e, form, _ = gc.text_window(r)
    assert (s, e, form) == (ts("2022-07-19 13:33"), ts("2022-07-21 04:20"), "incident_start_end")
    newest = gc.plain_text(gc.updates_of(r)[-1]["text"])
    assert "Google Cloud Storage:** On Tuesday, 19 July 2022 between 07:18 and 08:54" in newest
    s2, e2, _, _ = gc.window_in_text(newest)  # summary sentence of the full report
    assert (s2, e2) == (ts("2022-07-19 13:33"), ts("2022-07-21 04:20"))


def test_text_window_envelope_of_impact_windows():
    # 'Impact Window #1/#2/#3' labelled pairs: Apr 1 03:30 ... Apr 3 05:30 US/Pacific
    s, e, form, _ = gc.text_window(rec("EtHubEVR7CQBHiRMnViw"))
    assert (s, e, form) == (ts("2023-04-01 10:30"), ts("2023-04-03 12:30"), "incident_start_end_envelope")
    r = final("EtHubEVR7CQBHiRMnViw").loc["EtHubEVR7CQBHiRMnViw"]
    assert "text_window_differs" not in r.time_flags


def test_text_window_rejects_dst_gaps_and_overlaps():
    hdr = "(All Times US/Pacific)\n"
    amb = hdr + "Incident Start: 3 November 2024 01:10\nIncident End: 3 November 2024 03:00"
    gap = hdr + "Incident Start: 10 March 2024 02:10\nIncident End: 10 March 2024 04:00"
    assert gc.window_in_text(amb) is None and gc.window_in_text(gap) is None
    ok = hdr + "Incident Start: 10 March 2024 03:10\nIncident End: 10 March 2024 04:00"
    assert gc.window_in_text(ok)[0] == ts("2024-03-10 10:10")  # PDT after the change


def test_html_cleanup_keeps_literal_angle_brackets():
    d = final("DKBd4bk1U3ei8iBUBMQo").loc["DKBd4bk1U3ei8iBUBMQo"].description
    assert "version < 2.1\nWorkaround: Retry creation or create newer (>=2.1) Composer version" in d
    d = final("cloud-networking/17002").loc["cloud-networking/17002"].description
    assert "--instances=<instance1,instance2,...> --project=<your_project> --region=<region>" in d
    assert gc.plain_text("a <b>bold</b> &amp; <br>b") == "a bold &\nb"


def test_notification_clock_consistent():
    # created 10:11:23, only update 10:11:15: first/last notification both from the earliest clock
    r = final("EdoHcVkqXbPQmz3qYtqb").loc["EdoHcVkqXbPQmz3qYtqb"]
    assert r.first_notification == ts("2021-06-11 10:11:15") <= r.last_notification
    assert "last_notification_before_first" not in r.time_flags


def test_start_after_first_notice_flagged():
    # begin 2019-04-20 01:00Z although the 2019-04-19 04:20Z update says mitigation is in place
    r = final("google-stackdriver/19002").loc["google-stackdriver/19002"]
    assert r.start_time == ts("2019-04-20 01:00")  # not corrected
    assert "start_after_first_notice" in r.time_flags


def test_link_eras_reports_snapshot_times():
    scans = [[("a/1", "old", ts("2021-01-01"), "X", True)], [("b/1", "old", ts("2021-01-02"), "Y", True)],
             [("idnew", "new", ts("2021-01-01"), "X", True)]]
    vers = pd.DataFrame({"first_seen": [ts("2021-04-01"), ts("2021-04-02"), ts("2021-04-20")],
                         "last_seen": [ts("2021-04-01"), ts("2021-04-19"), ts("2021-04-20")]})
    assert g.link_eras(scans, vers) == {}  # no (begin, service) match with the last old version
    scans[2] = [("idnew", "new", ts("2021-01-02"), "Y", True)]
    assert g.link_eras(scans, vers) == {"idnew": "b/1"}
    with pytest.raises(ValueError, match="2021-04-19"):
        g.link_eras([scans[1], [("x", "new", ts("2021-01-02"), "Y", True)], scans[1]], vers)



# --- data review: onset in text, duplicates/links, multi-regions in text ------------------

def test_text_onset_earlier_than_begin():
    # begin 2020-12-15 10:01Z; text 'beginning at Monday, 2020-12-14 12:00 US/Pacific' = 12-14 20:00Z
    assert gc.text_onset(rec("cloud-networking/20011"))[0] == ts("2020-12-14 20:00")
    r = final("cloud-networking/20011").loc["nGFv79FDfTbWfKU2aHRK"]
    assert r.start_time == ts("2020-12-15 10:01:01")  # begin kept
    assert "text_onset_earlier" in r.time_flags and "text_onset_later" not in r.time_flags


def test_text_onset_later_than_begin():
    # begin 2017-01-21 02:00Z; 'beginning at Friday, 2017-01-21 18:15 US/Pacific' (posted 01-21 08:06Z: date typo)
    r = final("bigquery/18025").loc["bigquery/18025"]
    assert "text_onset_later" in r.time_flags


def test_text_onset_within_tolerance_and_forms():
    # 'beginning Thursday, 2018-01-25 11:23 US/Pacific' = 19:23Z vs begin 19:05Z -> no flag
    assert gc.text_onset(rec("storage/18001"))[0] == ts("2018-01-25 19:23")
    r = final("storage/18001").loc["storage/18001"]
    assert "text_onset" not in r.time_flags
    assert gc.text_onset({"updates": [{"when": "2020-01-01T00:00:00Z",
                                       "text": "issue beginning at 12:13 US/Pacific"}]}) is None  # no date
    assert gc.text_onset({"updates": [{"when": "2020-01-01T00:00:00Z",
                                       "text": "beginning on 2019-12-31 10:00"}]}) is None  # no zone


def test_possible_duplicate_touching():
    # same product and title; second starts 36 min after the first ended
    out = final("wkgW3cQ2hSYTJ2FdoUPu", "VFJvYvv8SrfDs1oe45H3")
    assert "possible_duplicate_of:wkgW3cQ2hSYTJ2FdoUPu" in out.loc["VFJvYvv8SrfDs1oe45H3"].time_flags
    assert "possible_duplicate" not in out.loc["wkgW3cQ2hSYTJ2FdoUPu"].time_flags
    assert len(out) == 2  # rows are kept


def test_possible_duplicate_product_lists_overlap():
    # identical times/titles; service_name product lists differ but share products
    out = final("LdVmYRCym6X8E7ELZCtp", "k8vzThdsK2b8EviustGQ")
    flags = out.loc["LdVmYRCym6X8E7ELZCtp"].time_flags + out.loc["k8vzThdsK2b8EviustGQ"].time_flags
    assert flags.count("possible_duplicate_of:") == 1


def test_not_duplicate_when_far_apart():
    out = final("wkgW3cQ2hSYTJ2FdoUPu", "cloud-networking/20011")
    assert not out.time_flags.str.contains("possible_duplicate").any()


def test_linked_to_other_incident():
    # 'Our engineers have determined this issue to be linked to a single Google incident ...
    #  https://status.cloud.google.com/incident/zall/20003'
    out = final("cloud-dataflow/20002", "zall/20003")
    assert "linked_to:zall/20003" in out.loc["cloud-dataflow/20002"].time_flags.split(";")
    assert gc.linked_incidents(rec("cloud-dataflow/20002")) == ["zall/20003"]
    # target not in the output -> no flag
    assert "linked_to" not in final("cloud-dataflow/20002").loc["cloud-dataflow/20002"].time_flags


def test_text_multi_region_mapped():
    # 'US multi-region' in the text -> us, scope multi_region
    r = final("cloud-datastore/21001").loc["zpowCsUWo6sthoEFHA7n"]
    assert (r.regions, r.scope, r.location_source) == ("us", "multi_region", "text")
    assert gc.text_multi_regions("Multi-region/US: BigQuery latency")[0] == ["us"]
    assert gc.text_multi_regions("errors in EU multi-regions and Asia multi-region")[0] == ["asia", "eu"]
    assert gc.text_multi_regions("App Engine apps in us-central")[0] == []  # old name, not mapped


def test_us_region_wording_not_mapped():
    # 'Google Cloud Storage in the US region' is ambiguous (not 'multi-region') -> no location
    r = final("storage/18001").loc["storage/18001"]
    assert (r.regions, r.location_source) == ("", "none")


# --- phase 2: severity, precision, impacts ---------------------------------------------

def test_severity_mapping_and_precision(df):
    assert gs_map() == {"low": "informational", "medium": "degraded", "high": "outage"}
    r = df.loc["cloud-networking/18012"]  # severity high
    assert (r.severity_raw, r.severity) == ("high", "outage")
    assert (r.start_precision_min, r.end_precision_min) == (1, 1)
    out = g.build_from_docs([doc("v1_old_first")])  # no end yet
    assert out.start_precision_min[0] == 1 and pd.isna(out.end_precision_min[0])


def gs_map():
    return dict(g.SEVERITY)


def test_severity_matches_status_impact_in_new_records():
    impact = {"SERVICE_INFORMATION": "informational", "SERVICE_DISRUPTION": "degraded", "SERVICE_OUTAGE": "outage"}
    recs = [f["record"] for f in FINAL.values() if f["record"].get("status_impact")]
    assert len(recs) >= 5
    for r in recs:
        assert g.SEVERITY[r["severity"]] == impact[r["status_impact"]]


@pytest.fixture(scope="module")
def impacts():
    inc, imp = g.build_from_docs([doc(n) for n in ALL], impacts=True)
    assert schema.validate(inc) == [] and schema.validate_impacts(imp, inc) == []
    return inc, imp


def test_impacts_one_row_per_region(impacts):
    inc, imp = impacts
    rows = imp[imp.incident_id == "fmEL9i2fArADKawkZAa2"]  # 24 products, 1 feed region -> 1 row
    products = [p["title"] for p in next(r for r in doc("v6_new_2022")[2] if r["id"] == "fmEL9i2fArADKawkZAa2")["affected_products"]]
    assert len(rows) == 1 and rows.region.iloc[0] == "europe-west2"
    assert rows.service.iloc[0] == ";".join(sorted(set(products))) and rows.evidence.iloc[0] == "feed_unpaired"
    assert (rows.start_time == ts("2022-07-19 13:33")).all() and set(rows.severity) == {"degraded"}
    multi = imp[imp.incident_id == "VyXTBnEn61WzRiTBw3AA"]  # Cloud Spanner, nam8 + us-west1
    assert sorted(multi.region) == ["nam8", "us-west1"] and set(multi.service) == {"Cloud Spanner"}


def test_impacts_text_regions_and_no_region(impacts):
    inc, imp = impacts
    t = imp[imp.incident_id == "cloud-sql/20006"]  # 'europe-west2-a' in the title
    assert list(zip(t.service, t.region, t.evidence)) == [("Google Cloud SQL", "europe-west2", "text")]
    n = imp[imp.incident_id == "zall/20013"]  # no location (global, none listed)
    assert list(zip(n.region, n.evidence)) == [("", "feed_unpaired")]
    assert set(imp.incident_id) == set(inc.incident_id)
    assert (imp.metro == "").all() and (imp.country == "").all() and (imp.subdivision == "").all()


def test_impacts_text_multi_region():
    inc, imp = g.build_from_docs([(FINAL["cloud-datastore/21001"]["first_seen"], FINAL["cloud-datastore/21001"]["last_seen"],
                                   [rec("cloud-datastore/21001")])], impacts=True)
    assert list(zip(imp.region, imp.evidence)) == [("us", "text")]


def test_impacts_rows_equal_regions(impacts):
    inc, imp = impacts
    per = imp.groupby("incident_id").size()
    nreg = inc.set_index("incident_id")["regions"].map(lambda r: max(1, len([x for x in r.split(";") if x])))
    assert (per.sort_index() == nreg.sort_index()).all()
    # a multi-product incident with several feed regions: one row per region, same product list
    inc2, imp2 = g.build_from_docs([(FINAL["pZF1y9HXi6LpyKDuCDf7"]["first_seen"], FINAL["pZF1y9HXi6LpyKDuCDf7"]["last_seen"],
                                     [rec("pZF1y9HXi6LpyKDuCDf7")])], impacts=True)
    assert len(imp2) == len(inc2.regions[0].split(";")) and imp2.service.nunique() == 1



# --- phase 3: reviews, source_id, events ---------------------------------------------------

def final_events(*keys, extra_docs=()):
    by_version = {}
    for k in keys:
        f = FINAL[k]
        by_version.setdefault(f["sha1"], (f["first_seen"], f["last_seen"], []))[2].append(f["record"])
    return g.build_from_docs(list(by_version.values()) + list(extra_docs), impacts="events")


def test_review_full_mini_and_issue_summary(df):
    r = df.loc["fmEL9i2fArADKawkZAa2"]  # '## Incident Report' update
    assert r.has_review and r.review_url == "https://status.cloud.google.com/incidents/fmEL9i2fArADKawkZAa2"
    assert "mini_review" not in r.time_flags
    old = df.loc["cloud-networking/18012"]  # 'ISSUE SUMMARY' (old format URL)
    assert old.review_url == "https://status.cloud.google.com/incident/cloud-networking/18012"
    m = final("k8vzThdsK2b8EviustGQ").loc["k8vzThdsK2b8EviustGQ"]  # '# Mini Incident Report' only
    assert m.review_url.endswith("/incidents/k8vzThdsK2b8EviustGQ") and "mini_review" in m.time_flags
    assert m.has_review  # mini reports count
    none = final("google-stackdriver/19002").loc["google-stackdriver/19002"]
    assert none.review_url == "" and not none.has_review


def test_review_posted_on_other_incident():
    # 'For a full Incident Report, please refer to https://status.cloud.google.com/incidents/fmEL9i2f...'
    r = final("mLBHeCxhRia17anXCSX1").loc["mLBHeCxhRia17anXCSX1"]
    assert r.review_url == "https://status.cloud.google.com/incidents/fmEL9i2fArADKawkZAa2"
    assert "review_elsewhere" in r.time_flags and "mini_review" not in r.time_flags
    # 'A formal incident report is still forthcoming. A detailed incident report has been posted ... 19009'
    r = final("compute/19003").loc["compute/19003"]
    assert r.review_url.endswith("/incident/cloud-networking/19009")


def test_review_headings():
    assert gc.REVIEW_FULL_RE.search("x\n# ISSUE SUMMARY (All times in US/Pacific daylight time)\nOn ...")
    assert gc.REVIEW_FULL_RE.search("INCIDENT REPORT (Combined GCP / WS)\nSummary")
    assert not gc.REVIEW_FULL_RE.search("We will publish an Incident Report once our investigation completes.")
    assert gc.REVIEW_MINI_RE.search("**Mini Incident Report while full Incident Report is prepared**")
    assert not gc.REVIEW_FULL_RE.search("# Mini Incident Report")


def test_source_id_per_post(impacts):
    inc, imp = impacts
    assert (imp.source_id == imp.incident_id).all() and (imp.source_id != "").all()


def test_event_from_explicit_links():
    # fmEL9 (parent) + XVq5 ('Please refer to GCE posting', 'For a full Incident Report, please refer to fmEL9')
    # + mLBH ('For a full Incident Report, please refer to fmEL9')
    ev, imp = final_events("XVq5om2XEDSqLtJZUvcH", "mLBHeCxhRia17anXCSX1", extra_docs=[doc("v6_new_2022")])
    assert schema.validate(ev) == [] and schema.validate_impacts(imp, ev) == []
    e = ev.set_index("incident_id").loc["fmEL9i2fArADKawkZAa2"]
    assert "posts:3" in e.time_flags.split(";")
    assert set(imp[imp.incident_id == "fmEL9i2fArADKawkZAa2"].source_id) == {
        "fmEL9i2fArADKawkZAa2", "XVq5om2XEDSqLtJZUvcH", "mLBHeCxhRia17anXCSX1"}
    assert e.start_time == ts("2022-07-19 13:33") and e.regions == "europe-west2"
    assert e.review_url.endswith("/incidents/fmEL9i2fArADKawkZAa2")
    assert "6PM5mNd43NbMqjCZ5REh" in set(ev.incident_id)  # unrelated post in v6 stays its own event


def test_event_from_old_format_children():
    # compute/19003 -> cloud-networking/19009 (incident report link); one event, parent = 19009
    ev, imp = final_events("compute/19003", "cloud-networking/19009")
    assert list(ev.incident_id) == ["cloud-networking/19009"]
    e = ev.iloc[0]
    assert e.start_time == ts("2019-06-02 18:45:20")  # min of members
    assert e.severity == "outage" and "posts:2" in e.time_flags
    assert sorted(imp.source_id.unique()) == ["cloud-networking/19009", "compute/19003"]
    # each member keeps its own service in the impacts
    assert set(imp[imp.source_id == "compute/19003"].service) == {"Google Compute Engine"}


def test_title_only_duplicates_not_joined():
    # App Engine Flex: resolved 15:01 PST, then a new onset at 15:52 PST -> two events
    ev, _ = final_events("wkgW3cQ2hSYTJ2FdoUPu", "VFJvYvv8SrfDs1oe45H3")
    assert sorted(ev.incident_id) == ["VFJvYvv8SrfDs1oe45H3", "wkgW3cQ2hSYTJ2FdoUPu"]
    # Cloud Run: separate resolution notices, first ends 21:39:21, second begins 21:39:45
    ev, _ = final_events("5kFqcg27NjQ1nkYFpfMM", "H1ezzg8Ks93xvAWn8KNw")
    assert len(ev) == 2
    out = final("5kFqcg27NjQ1nkYFpfMM", "H1ezzg8Ks93xvAWn8KNw")  # still flagged
    assert "possible_duplicate_of:5kFqcg27NjQ1nkYFpfMM" in out.loc["H1ezzg8Ks93xvAWn8KNw"].time_flags


def test_identical_window_duplicates_joined():
    ev, _ = final_events("LdVmYRCym6X8E7ELZCtp", "k8vzThdsK2b8EviustGQ")  # identical start and end
    assert len(ev) == 1 and "posts:2" in ev.time_flags[0]
    ev3, _ = final_events("wkgW3cQ2hSYTJ2FdoUPu", "cloud-networking/20011")  # unrelated
    assert len(ev3) == 2


def test_event_gap_flag():
    # xEPvmza9 + csCAJWEP ('A detailed incident report can be found on: <xEPv url>'): the report
    # lists separate impact periods; the members' windows are 93 h apart
    ev, imp = final_events("xEPvmza98b93ZU9T9bvA", "csCAJWEPw1Nzuw1K2Wgp")
    assert list(ev.incident_id) == ["xEPvmza98b93ZU9T9bvA"]
    flags = ev.time_flags[0].split(";")
    assert "disjoint_impact_windows" in flags and any(f.startswith("event_gap_hours:") for f in flags)
    assert sorted(imp.source_id.unique()) == ["csCAJWEPw1Nzuw1K2Wgp", "xEPvmza98b93ZU9T9bvA"]


def test_event_bounds_from_members():
    from cloud_rebuild.sources import gcp_events as ge
    g_ = pd.DataFrame({
        "start_time": [ts("2019-06-06 18:53"), ts("2019-06-06 18:56")],
        "end_time": [pd.NaT, ts("2019-06-07 11:20")],
        "time_flags": ["no_end;removed_from_feed", "text_onset_earlier"],
        "first_notification": [ts("2019-06-06 19:00")] * 2, "last_notification": [ts("2019-06-07 11:20")] * 2,
        "first_seen": [ts("2019-06-06 20:00")] * 2, "last_seen": [ts("2019-06-08")] * 2,
        "start_precision_min": pd.array([1, 1], dtype="Int64"), "end_precision_min": pd.array([pd.NA, 1], dtype="Int64"),
    }, index=["a", "b"])
    out, flags = ge.aggregate_bounds(g_)
    assert out["start_time"] == ts("2019-06-06 18:53") and out["end_time"] == ts("2019-06-07 11:20")
    assert "no_end" not in flags and "member_without_end" in flags
    assert "text_onset_earlier" not in flags  # start comes from 'a', which has no onset flag
    assert pd.isna(out["end_precision_min"])  # one member without end precision


def test_redirect_phrases():
    r = {"updates": [{"when": "2020-01-01T00:00:00Z", "text":
         "Our engineers have determined this issue to be linked to a single Google\nincident. For regular "
         "status updates, please\nvisit [https://status.cloud.google.com/incident/zall/20001]"
         "(https://status.cloud.google.com/incident/zall/20001)."}]}
    assert gc.redirect_links(r) == ["zall/20001"]
    r2 = {"updates": [{"when": "2020-01-01T00:00:00Z", "text":
          "This is similar to https://status.cloud.google.com/incidents/abcdefghijklmnopqrst last week."}]}
    assert gc.redirect_links(r2) == []



def test_review_old_report_sections():
    # bigquery/18022: SUMMARY / DETAILED DESCRIPTION OF IMPACT / ROOT CAUSE / REMEDIATION AND PREVENTION
    r = final("bigquery/18022").loc["bigquery/18022"]
    assert r.has_review and r.review_url == "https://status.cloud.google.com/incident/bigquery/18022"
    # new-format mini reports use the same section names but stay mini
    assert gc.review_kind(rec("k8vzThdsK2b8EviustGQ")) == "mini"


def test_review_workspace_report_link():
    # 'A full incident report has been posted on the Google Workspace Status Dashboard [1]. [1] https://...'
    r = final("eReZJt87sr6aF4WS6k1S").loc["eReZJt87sr6aF4WS6k1S"]
    assert r.review_url == "https://www.google.com/appsstatus/dashboard/incidents/jPWZ4p7bTSq65P1b9Gfn"
    assert r.has_review and "review_elsewhere" in r.time_flags and "mini_review" not in r.time_flags
    # legacy G Suite link mapped to the migrated report (checked by hand)
    z = final("zall/20008").loc[FINAL["zall/20008"]["feed_key"]]  # final record is new-format
    assert z.review_url == "https://www.google.com/appsstatus/ir/bd9m3vkqwpvkk4j.pdf"


def test_relations_table():
    from cloud_rebuild.sources import gcp_status_feed as gsf
    docs = [(FINAL[k]["first_seen"], FINAL[k]["last_seen"], [rec(k)])
            for k in ("cloud-dataflow/20002", "zall/20003", "5kFqcg27NjQ1nkYFpfMM", "H1ezzg8Ks93xvAWn8KNw")]
    docs = sorted(docs, key=lambda d: pd.Timestamp(d[0]))
    vers = pd.DataFrame({"first_seen": [pd.Timestamp(d[0]) for d in docs], "last_seen": [pd.Timestamp(d[1]) for d in docs]})
    scans = [gsf.scan_records(d[2]) for d in docs]
    records = {gc.incident_key(r): r for d in docs for r in d[2]}
    _, rel = gsf.build(vers, scans, records, {}, {})
    got = set(map(tuple, rel[["source", "target", "type", "detail"]].values))
    assert ("cloud-dataflow/20002", "zall/20003", "same_event_link", "") in got
    assert ("cloud-dataflow/20002", "zall/20003", "mention", "") in got
    assert ("H1ezzg8Ks93xvAWn8KNw", "5kFqcg27NjQ1nkYFpfMM", "possible_duplicate", "title_only") in got
