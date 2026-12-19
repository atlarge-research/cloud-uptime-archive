import datetime as dt
from pathlib import Path

import pandas as pd

from cloud_rebuild import schema
from cloud_rebuild.sources import azure_common as ac
from cloud_rebuild.sources import azure_status_history as ash

FX = Path(__file__).parent / "fixtures" / "azure_status_history"


def _items(name):
    html = (FX / name).read_text(encoding="utf-8")
    return [
        {"post_date": it.post_date, "title": it.title, "tid": it.tracking_id, "text": it.text, "layout": it.layout,
         "key": (it.post_date, ac.title_key(it.title))}
        for it in ac.parse_history_html(html)
    ]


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
                "key": (dt.date(2024, 7, 13), ac.title_key(title))}
    parsed = {"a": [item("AAAA-111", "Storage - East US")], "b": [item("BBBB-222", "Compute - East US")]}
    incs = ash.link_versions([(ts("2024-07-13 01:00"), "a"), (ts("2024-07-13 02:00"), "b")], parsed)
    assert len(incs) == 2


def test_merge_same_window_reposted():
    def inc(title, date, fs, ls, text):
        it = {"post_date": date, "title": title, "tid": "", "text": text, "layout": "old", "key": (date, ac.title_key(title))}
        return {"first_seen": ts(fs), "last_seen": ts(ls), "n_snapshots": 1, "tids": set(), "titles": [title], "item": it}
    txt = "Summary of impact: Between 22:48 UTC on 08 Nov 2018 and 13:30 UTC on 09 Nov 2018, a subset of customers"
    a = inc("Azure App Service and Functions App - Mitigated", dt.date(2018, 11, 8), "2018-11-09 15:00", "2018-11-29 15:00", txt)
    b = inc("App Service and Azure Functions", dt.date(2018, 11, 9), "2018-11-29 16:00", "2019-02-07 09:00", txt)
    # same window but on the page at the same time: separate posts
    c = inc("Other post", dt.date(2018, 11, 9), "2018-11-20 00:00", "2018-12-01 00:00", txt)
    out = ash.merge_same_window([a, b])
    assert len(out) == 1 and out[0]["item"]["title"] == "App Service and Azure Functions"
    assert out[0]["first_seen"] == ts("2018-11-09 15:00")
    assert len(ash.merge_same_window([a, c])) == 2
