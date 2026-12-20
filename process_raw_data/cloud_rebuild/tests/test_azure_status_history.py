import datetime as dt
from pathlib import Path

import pandas as pd

from cloud_rebuild import schema
from cloud_rebuild.sources import azure_common as ac
from cloud_rebuild.sources import azure_status_history as ash

FX = Path(__file__).parent / "fixtures" / "azure_status_history"


def _items(name):
    html = (FX / name).read_text(encoding="utf-8")
    return [ash.item_dict(it) for it in ac.parse_history_html(html)]


def ts(s):
    return pd.Timestamp(s, tz="UTC")


def test_old_layout_dates_and_titles():
    items = _items("old_20181204T060001.html")
    assert [(i["post_date"], i["title"]) for i in items] == [
        (dt.date(2018, 12, 4), "Intermittent Network Degradation - South Central US - Mitigated"),
        (dt.date(2018, 11, 29), "Azure Data Lake Store/Data Lake Analytics - North Europe"),
        (dt.date(2018, 11, 28), "Storage - West US 2"),
    ]
    assert items[0]["text"].startswith("Summary of impact:")
    assert "Intermittent Network Degradation" not in items[0]["text"]  # title not repeated in the body


def test_new_layout_tracking_ids():
    items = _items("new_20250430T000001.html")
    assert [(i["post_date"], i["tid"]) for i in items] == [(dt.date(2025, 3, 18), "Z_SZ-NV8"), (dt.date(2025, 3, 3), "ZT0X-9B8")]
    assert "Tracking" not in items[0]["title"]


def test_link_versions_in_place_edit_with_new_title():
    """'Intermittent Network Degradation - South Central US - Mitigated' is replaced by
    'RCA - Networking - South Central US' on the same post date: one incident."""
    a, b = "old_20181204T060001.html", "old_20181206T220001.html"
    parsed = {a: _items(a), b: _items(b)}
    snaps = [(ts("2018-12-04 06:00:01"), a), (ts("2018-12-04 07:00:01"), a), (ts("2018-12-06 22:00:01"), b),
             (ts("2018-12-06 23:00:01"), b)]
    incs = ash.link_versions(snaps, parsed)
    assert len(incs) == 3
    net = [i for i in incs if "South Central US" in i["item"]["title"]][0]
    assert net["item"]["title"] == "RCA - Networking - South Central US"  # final = latest version
    assert net["first_seen"] == ts("2018-12-04 06:00:01") and net["last_seen"] == ts("2018-12-06 23:00:01")
    assert net["n_snapshots"] == 4
    df = ash.build_rows(incs)
    out = schema.conform(df)
    assert schema.validate(out) == []
    r = df[df["title"] == "RCA - Networking - South Central US"].iloc[0]
    assert r["start_time"] == ts("2018-12-04 02:48") and r["end_time"] == ts("2018-12-04 04:52")
    assert (r["regions"], r["location_source"], r["scope"]) == ("southcentralus", "title", "regional")
    assert r["incident_id"] == "azure:2018-12-04:networking-south-central-us"


def test_link_versions_flip_flop_and_missing_doc():
    """A page flipping back to an older version re-links by (date, title); a missing doc is skipped."""
    a, b = "old_20181204T060001.html", "old_20181206T220001.html"
    parsed = {a: _items(a), b: _items(b), "missing": None}
    snaps = [(ts("2018-12-04 06:00"), a), (ts("2018-12-06 22:00"), b), (ts("2018-12-06 23:00"), "missing"),
             (ts("2018-12-07 00:00"), a), (ts("2018-12-07 01:00"), b)]
    incs = ash.link_versions(snaps, parsed)
    assert len(incs) == 3


def test_tracking_ids_never_merged_when_different():
    def item(tid, title):
        return {"post_date": dt.date(2024, 7, 13), "title": title, "tid": tid, "text": "", "layout": "new",
                "key": (dt.date(2024, 7, 13), ac.title_key(title)), "start": None, "end": None}
    parsed = {"a": [item("AAAA-111", "Storage - East US")], "b": [item("BBBB-222", "Compute - East US")]}
    incs = ash.link_versions([(ts("2024-07-13 01:00"), "a"), (ts("2024-07-13 02:00"), "b")], parsed)
    assert len(incs) == 2


def test_merge_same_window_reposted():
    def inc(title, date, fs, ls, text):
        it = {"post_date": date, "title": title, "tid": "", "text": text, "layout": "old", "key": (date, ac.title_key(title))}
        return {"first_seen": ts(fs), "last_seen": ts(ls), "n_snapshots": 1, "tids": set(), "titles": [title], "item": it,
                "versions": []}
    txt = "Summary of impact: Between 22:48 UTC on 08 Nov 2018 and 13:30 UTC on 09 Nov 2018, a subset of customers"
    a = inc("Azure App Service and Functions App - Mitigated", dt.date(2018, 11, 8), "2018-11-09 15:00", "2018-11-29 15:00", txt)
    b = inc("App Service and Azure Functions", dt.date(2018, 11, 9), "2018-11-29 16:00", "2019-02-07 09:00", txt)
    # same window but on the page at the same time: separate posts
    c = inc("Other post", dt.date(2018, 11, 9), "2018-11-20 00:00", "2018-12-01 00:00",
            "Summary of impact: Between 22:48 UTC on 08 Nov 2018 and 13:30 UTC on 09 Nov 2018, Storage accounts in West Europe were unreachable and requests failed.")
    out = ash.merge_same_window([a, b])
    assert len(out) == 1 and out[0]["item"]["title"] == "App Service and Azure Functions"
    assert out[0]["first_seen"] == ts("2018-11-09 15:00")
    assert len(ash.merge_same_window([a, c])) == 2


# ---- review regressions (real snapshots, trimmed to the posts concerned) ----

def test_b1_unrelated_replacement_on_same_date_is_not_an_edit():
    """2018-10-25 00:00 shows 'Azure Machine Learning Studio Web Service' (10/24); at 01:00 the only
    10/24 post is 'Networking in West US' (22:40-00:03). Same date, one out / one in, but nothing in
    common: two incidents."""
    a, b = "b1_20181025T000001.html", "b1_20181025T010001.html"
    parsed = {a: _items(a), b: _items(b)}
    incs = ash.link_versions([(ts("2018-10-25 00:00:01"), a), (ts("2018-10-25 01:00:01"), b)], parsed)
    titles = sorted(i["item"]["title"] for i in incs)
    assert titles == ["Azure Machine Learning Studio Web Service", "Networking in West US"]
    net = [i for i in incs if i["item"]["title"] == "Networking in West US"][0]
    assert net["first_seen"] == ts("2018-10-25 01:00:01")


def test_b2_cause_time_is_not_impact_start_and_earlier_window():
    """RCA - South Central US: 'At 08:42 UTC, lightning caused ...' is the cause (Summary of event);
    'Customer impact began at approximately 09:29 UTC' is the start; end 08:40 UTC 7 Sep."""
    a, b = "b2_20180911T000001.html", "b2_20181203T090002.html"
    parsed = {a: _items(a), b: _items(b)}
    incs = ash.link_versions([(ts("2018-09-11 00:00:01"), a), (ts("2018-12-03 09:00:02"), b)], parsed)
    assert len(incs) == 1  # compatible impact windows: same incident
    r = ash.build_rows(incs).iloc[0]
    assert r["title"] == "RCA - South Central US"
    assert r["start_time"] == ts("2018-09-04 09:29") and r["end_time"] == ts("2018-09-07 08:40")
    # without the explicit end sentence in the RCA, the earlier version's window supplies the end
    final = dict(incs[0]["item"])
    final["text"] = final["text"].replace("full mitigation was not until", "work continued until")
    tf = ac.time_fields(final["text"], final["post_date"])
    assert tf["start_time"] == ts("2018-09-04 09:29") and tf["end_time"] is None
    tf2, fl = ash.fill_from_earlier(tf, incs[0]["versions"])
    assert tf2["end_time"] == ts("2018-09-07 08:40") and fl == ["end_from_earlier_version"]


def test_s1_verbatim_copy_under_two_titles_is_one_incident():
    f = "s1_20181214T060001.html"
    items = _items(f)
    vm, de = items
    incs = [
        {"first_seen": ts("2018-09-17 22:00:01"), "last_seen": ts("2018-12-14 06:00:01"), "n_snapshots": 1,
         "tids": set(), "titles": [vm["title"]], "item": vm, "versions": []},
        {"first_seen": ts("2018-10-05 22:00:01"), "last_seen": ts("2018-12-14 06:00:01"), "n_snapshots": 1,
         "tids": set(), "titles": [de["title"]], "item": de, "versions": []},
    ]
    out = ash.merge_same_window(incs)
    assert len(out) == 1
    rows = ash.build_rows(out)
    r = rows.iloc[0]
    assert r["title"] == "Virtual Machines - Metrics Unavailable"
    assert "Also posted as: Metrics Missing - Germany" in r["description"]
    assert "merged_reposts" in r["time_flags"]


def test_s1_group_guard_blocks_bridge_between_tracking_ids():
    txt = "Summary of impact: Between 10:00 and 12:00 UTC on 01 Oct 2019, customers in West Europe failed."
    def inc(tid, title, fs, ls):
        it = {"post_date": dt.date(2019, 10, 1), "title": title, "tid": tid, "text": txt, "layout": "old",
              "key": (dt.date(2019, 10, 1), ac.title_key(title))}
        return {"first_seen": ts(fs), "last_seen": ts(ls), "n_snapshots": 1, "tids": {tid} - {""},
                "titles": [title], "item": it, "versions": []}
    a = inc("AAAA-111", "Storage - West Europe", "2019-10-01 12:00", "2019-10-02 00:00")
    x = inc("", "Storage - West Europe", "2019-10-01 13:00", "2019-10-01 20:00")
    b = inc("BBBB-222", "Storage - West Europe", "2019-10-02 01:00", "2019-10-03 00:00")
    out = ash.merge_same_window([a, x, b])
    assert len(out) == 2
    assert all(len(o["tids"]) <= 1 for o in out)


def test_s7_invalid_pages_are_unavailable_not_empty():
    for name in ("s7_invalid_de916ebd.html", "s7_invalid_e492e28a.html"):
        status, items = ash.parse_raw((FX / name).read_bytes())
        assert (status, items) == ("invalid", None)
    status, items = ash.parse_raw((FX / "old_20181204T060001.html").read_bytes())
    assert status == "parsed" and len(items) == 3
    # an unavailable snapshot between two versions does not end or re-link anything
    a, b = "old_20181204T060001.html", "old_20181206T220001.html"
    parsed = {a: _items(a), b: _items(b), "bad": None}
    incs = ash.link_versions([(ts("2018-12-04 06:00"), a), (ts("2018-12-05 00:00"), "bad"), (ts("2018-12-06 22:00"), b)], parsed)
    assert len(incs) == 3


def test_post_date_flags_are_kept():
    it = ac.HistoryItem(dt.date(2018, 12, 4), "X", "X", "", "Summary of impact: Between 01:00 and 02:00 UTC on 04 Dec 2018, a", "old",
                        ["post_month_mismatch"])
    d = ash.item_dict(it)
    inc = {"first_seen": ts("2018-12-04"), "last_seen": ts("2018-12-04"), "n_snapshots": 1, "tids": set(),
           "titles": ["X"], "item": d, "versions": []}
    assert "post_month_mismatch" in ash.build_rows([inc]).iloc[0]["time_flags"]


def _run(seq):
    parsed = {name: _items(name) for _, name in seq}
    incs = ash.absorb_notices(ash.merge_same_window(ash.link_versions([(ts(t), n) for t, n in seq], parsed)))
    return ash.build_rows(incs)


def test_s5_superseded_notice_merged_into_target():
    # 2018-01-15 04:00: "Multiple Azure Service - West US" ("Communications will be posted in a separate,
    # updated message") next to the real "Multiple Azure Services - West US"
    df = _run([("2018-01-15 04:00:01", "s5_20180115T040001.html")])
    assert list(df["title"]) == ["Multiple Azure Services - West US"]
    r = df.iloc[0]
    assert "merged_notice" in r["time_flags"] and "Superseded notice: Multiple Azure Service - West US" in r["description"]
    # 2018-11-28: SQL pointer ("further updates ... under tracking ID R6Y4-7WG") -> Storage - West US 2
    df = _run([("2018-11-28 06:00:01", "s5_20181128T060001.html"), ("2018-11-28 15:00:01", "s5_20181128T150001.html")])
    stor = df[df["title"].str.startswith("Storage - West US 2")]
    assert len(stor) == 1 and not df["title"].str.contains("Azure SQL Connectivity").any()
    assert stor.iloc[0]["first_seen"] == ts("2018-11-28 06:00:01")


def test_s5_unresolvable_notice_flagged():
    # ML Studio (2018-10-24) points to the portal; no other post of that date shares words/regions
    df = _run([("2018-10-25 00:00:01", "b1_20181025T000001.html")])
    r = df.iloc[0]
    assert "superseded_notice" in r["time_flags"] and r["scope"] == "unspecified"
