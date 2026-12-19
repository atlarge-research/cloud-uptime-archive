from pathlib import Path

import pandas as pd

from cloud_rebuild import schema
from cloud_rebuild.sources import azure_dashboard as ad

FX = Path(__file__).parent / "fixtures" / "azure_dashboard"


def ts(s):
    return pd.Timestamp(s, tz="UTC")


def test_parse_aad_2020_non_regional_counted_once():
    r = ad.parse_dashboard((FX / "dash_20200929T000001.html").read_bytes())
    # the Warning is shown in the "*Non-Regional" column of every geography table (and again in the
    # "Impacted services" block); it is one cell
    assert r["cells"] == [("Azure Active Directory", "Non-Regional", "Warning")]
    assert len(r["banners"]) == 1
    b = r["banners"][0]
    assert b["level"] == "Warning"
    assert b["title"].startswith("Authentication errors across multiple Microsoft or Azure services")
    assert "21:25 UTC" in b["text"]


def test_parse_2025_layout_banner_tracking_id_and_current_impact_skipped():
    r = ad.parse_dashboard((FX / "dash_2025_PLP3-1W8.html").read_bytes())
    cols = {c for _, c, _ in r["cells"]}
    assert cols == {"East US 2"}
    services = {s for s, _, _ in r["cells"]}
    assert "Virtual Machines" in services and len(services) == 14
    assert [b["tracking_id"] for b in r["banners"]] == ["PLP3-1W8"]


def test_parse_2017_all_good():
    r = ad.parse_dashboard((FX / "dash_20171122T060001.html").read_bytes())
    assert r["cells"] == [] and r["n_tables"] > 0


def test_parse_german_headers_map_to_codes():
    from cloud_rebuild.sources import azure_common as ac
    r = ad.parse_dashboard((FX / "dash_20220831T120201_de_headers.html").read_bytes())
    cols = {c for _, c, _ in r["cells"]}
    assert "Australien, Osten" in cols
    assert all(ac.region_code(c) for c in cols if "Non-Regional" not in c)


def _snaps(times, sha):
    return [(ts(t), sha[i]) for i, t in enumerate(times)]


def test_intervals_and_grouping():
    A = ("Storage", "eastus", "Warning")
    B = ("Storage", "westus", "Warning")
    C = ("Storage", "westus", "Critical")
    D = ("Compute", "eastus", "Warning")
    states = {"g": frozenset(), "a": frozenset({A}), "ab": frozenset({A, B}), "ac": frozenset({A, C}), "d": frozenset({D})}
    times = ["2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 02:00", "2020-01-01 03:00", "2020-01-01 04:00",
             "2020-01-01 05:00", "2020-01-01 06:00", "2020-01-01 07:00"]
    seq = ["g", "a", "ab", "ac", "g", "d", "missing", "g"]
    ivs = ad.build_intervals(_snaps(times, seq), states)
    by = {iv["key"]: iv for iv in ivs}
    assert by[A]["first_seen"] == ts("2020-01-01 01:00") and by[A]["end"] == ts("2020-01-01 04:00")
    assert by[B]["end"] == ts("2020-01-01 03:00")  # first snapshot not showing it
    assert by[C]["first_seen"] == ts("2020-01-01 03:00")
    # the missing snapshot is skipped: D ends at the next valid snapshot
    assert by[D]["end"] == ts("2020-01-01 07:00")
    incs = ad.group_incidents(ivs)
    storage = [i for i in incs if i["service"] == "Storage"]
    assert len(storage) == 1  # overlapping intervals across regions and levels
    df = ad.build_rows(incs, [])
    out = schema.conform(df)
    assert schema.validate(out) == []
    s = df[df["service_name"] == "Storage"].iloc[0]
    assert s["severity_raw"] == "Critical" and s["regions"] == "eastus;westus" and s["scope"] == "multi_region"
    assert s["start_time"] == ts("2020-01-01 01:00") and s["end_time"] == ts("2020-01-01 04:00")
    assert s["time_flags"].split(";")[0] == "poll_1h"
    assert s["incident_id"] == "azure-dashboard:storage:20200101T010000"


def test_gap_and_3h_cadence_flags():
    A = ("Storage", "eastus", "Warning")
    states = {"g": frozenset(), "a": frozenset({A})}
    # 3-hourly polling
    ivs = ad.build_intervals(_snaps(["2021-01-01 00:00", "2021-01-01 03:00", "2021-01-01 06:00", "2021-01-01 09:00"],
                                    ["g", "a", "a", "g"]), states)
    row = ad.build_rows(ad.group_incidents(ivs), []).iloc[0]
    assert row["time_flags"].split(";")[0] == "poll_3h"
    assert row["end_time"] == ts("2021-01-01 09:00")
    # a 10 h hole in the archive after the last snapshot showing it: end at that snapshot + flag
    ivs = ad.build_intervals(_snaps(["2021-01-01 00:00", "2021-01-01 01:00", "2021-01-01 11:00"], ["g", "a", "g"]), states)
    row = ad.build_rows(ad.group_incidents(ivs), []).iloc[0]
    assert row["end_time"] == ts("2021-01-01 01:00")
    assert "snapshot_gap" in row["time_flags"]


def test_non_regional_only_is_unspecified_and_banner_in_description():
    A = ("Azure Active Directory", "Non-Regional", "Warning")
    states = {"g": frozenset(), "a": frozenset({A})}
    ivs = ad.build_intervals(_snaps(["2020-09-28 22:00", "2020-09-28 23:00", "2020-09-29 00:00"], ["g", "a", "g"]), states)
    banner = [(ts("2020-09-28 23:00"), [{"level": "Warning", "title": "Authentication errors", "tracking_id": "",
                                         "text": "Starting at approximately 21:25 UTC"}])]
    row = ad.build_rows(ad.group_incidents(ivs), banner).iloc[0]
    assert (row["regions"], row["location_raw"], row["location_source"], row["scope"]) == ("", "Non-Regional", "dashboard_cell", "unspecified")
    assert "Authentication errors" in row["description"]
