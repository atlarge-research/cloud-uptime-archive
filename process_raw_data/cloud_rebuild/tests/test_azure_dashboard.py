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
    assert s["incident_id"] == "azure-dashboard-cell:storage:20200101T010000"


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


def _banner(title, tid="", text=""):
    return {"level": "Warning", "title": title, "tracking_id": tid, "text": text}


def test_outage_grouping_rules():
    VM = ("Virtual Machines", "eastus2", "Warning")
    ST = ("Storage", "eastus2", "Warning")
    AAD = ("Azure Active Directory", "Non-Regional", "Warning")
    KV = ("Key Vault", "westeurope", "Warning")
    SQL = ("SQL Database", "westeurope", "Warning")
    BK = ("Backup", "japaneast", "Warning")
    states = {"g": frozenset(), "1": frozenset({VM, ST}), "2": frozenset({VM}), "3": frozenset({AAD, KV, SQL, BK}),
              "4": frozenset({BK})}
    times = [f"2023-01-01 {h:02d}:00" for h in range(0, 24, 3)]
    seq = ["g", "1", "2", "g", "3", "3", "4", "g"]
    ivs = ad.build_intervals(_snaps(times, seq), states)
    cells = ad.build_rows(ad.group_incidents(ivs), [])
    b1 = _banner("Networking issues impacting Azure Services in East US 2 - Investigating", "PLP3-1W8", "East US 2 ...")
    b1m = _banner("Networking issues impacting Azure Services in East US 2 - Mitigated", "PLP3-1W8", "East US 2 ...")
    b2 = _banner("Authentication errors - Investigating", "", "Azure Active Directory sign-in errors")
    b2m = _banner("Authentication errors - Mitigated", "", "Azure Active Directory sign-in errors; Key Vault, SQL Database")
    b3 = _banner("Storage - West Europe - Investigating", "", "Storage in West Europe; SQL Database impacted")
    btl = [(ts(times[1]), [b1]), (ts(times[2]), [b1m]), (ts(times[4]), [b2, b3]), (ts(times[5]), [b2m, b3])]
    out = ad.group_outages(cells, btl)
    assert schema.validate(schema.conform(out)) == []
    by_id = out.set_index("incident_id")
    # rule 1: both services under the tracking ID
    o1 = by_id.loc["azure-dashboard:PLP3-1W8"]
    assert o1["service_name"] == "Storage;Virtual Machines" and o1["_rule"] == 1
    assert o1["start_time"] == ts(times[1]) and o1["end_time"] == ts(times[3]) and o1["regions"] == "eastus2"
    assert "grouped_by_tracking_id" in o1["time_flags"] and o1["time_flags"].startswith("poll_3h")
    assert o1["title"].endswith("Mitigated")  # latest banner version
    # two banners shown: AAD, Key Vault -> b2 (b2m names them); SQL Database named by both -> ambiguous;
    # Backup named by neither, no region match -> ambiguous
    o2 = out[out["_rule"] == 2].iloc[0]
    # SQL Database (ambiguous: named by both banners) starts in the same snapshot as Key Vault and shares
    # its West Europe column -> joined to that outage
    assert set(o2["service_name"].split(";")) == {"Azure Active Directory", "Key Vault", "SQL Database"}
    assert "joined_ambiguous_cells" in o2["time_flags"]
    assert o2["scope"] == "regional" and o2["regions"] == "westeurope"
    r3 = out[out["_rule"] == 3]
    assert set(r3["service_name"]) == {"Backup"}
    assert all("banner_ambiguous" in f for f in r3["time_flags"])
    # the West Europe storage banner b3 was a candidate of the ambiguous cells: not a banner-only event
    assert (out["_rule"] == 4).sum() == 0
    assert len(out) == 3


def test_banner_threads_link_versions():
    b = [_banner("Storage - West Europe - Investigating"), _banner("Storage - West Europe - Mitigated")]
    th, per, find = ad.banner_threads([(ts("2020-01-01 00:00"), [b[0]]), (ts("2020-01-01 01:00"), [b[1]]),
                                       (ts("2020-03-01 00:00"), [b[0]])])
    # same title within 6 h -> one thread; the same title two months later is a new thread
    assert [k for here in per for k, _ in here] == [0, 0, 1]


# ---- review regressions: whole pipeline on real (trimmed) snapshots ----
import json
from cloud_rebuild.sources import azure_common as ac


def pipeline(seq):
    """seq = [(time, fixture name or None for an error page)] -> (cells, outages)."""
    states, banners, snaps = {}, {}, []
    for t, name in seq:
        if name is None:
            snaps.append((ts(t), "error"))
            continue
        r = ad.parse_dashboard((FX / f"{name}.html").read_bytes())
        if r["n_tables"]:
            states[name] = frozenset((ad.clean_service(s), ac.region_code(c) or c, lv) for s, c, lv in r["cells"])
            banners[name] = r["banners"]
        snaps.append((ts(t), name))
    ivs = ad.build_intervals(snaps, states)
    incs = ad.group_incidents(ivs)
    btl = [(t, banners[s], states[s]) for t, s in snaps if s in states]
    incs = ad.split_by_banner_regions(incs, btl)
    cells = ad.build_rows(incs, btl)
    outages = ad.group_outages(cells, btl)
    assert schema.validate(schema.conform(cells)) == [] and schema.validate(schema.conform(outages)) == []
    return cells, outages


def test_b3_touching_polls_do_not_merge_independent_outages():
    # Traffic Manager (Starting at 12:46) at 17:00/18:00, then App Service Canada Central (12:05) at 19:00
    cells, out = pipeline([("2018-04-26 17:00:01", "b3_20180426T170001"), ("2018-04-26 18:00:01", "b3_20180426T180001"),
                           ("2018-04-26 19:00:01", "b3_20180426T190001")])
    tm = out[out["service_name"].str.contains("Traffic Manager")]
    app = out[out["service_name"].str.contains("App Service")]
    assert len(tm) == 1 and len(app) == 1 and tm.index[0] != app.index[0]
    assert "App Service" not in tm.iloc[0]["service_name"] and tm.iloc[0]["title"] == "Traffic Manager"
    # USGov Virginia VMs (03:00 EST) then App Service portal experience (21:46 UTC): separate
    cells, out = pipeline([("2018-05-30 19:00:02", "b3_20180530T190002"), ("2018-05-30 20:00:01", "b3_20180530T230001")])
    vm = out[out["title"].str.contains("USGov Virginia")]
    assert len(vm) == 1 and "App Service" not in vm.iloc[0]["service_name"]


def test_b4_tracking_id_replaced_is_one_outage_with_alias():
    cells, out = pipeline([("2025-01-09 12:00:01", "b4_20250109T120001"), ("2025-01-09 15:00:01", "b4_20250109T150001")])
    assert list(out["incident_id"]) == ["azure-dashboard:PLP3-1W8"]
    r = out.iloc[0]
    assert "tracking_id_aliases" in r["time_flags"] and "8LS6-1B8" in r["description"]
    assert r["_banner_tids"] == "PLP3-1W8;8LS6-1B8"
    assert "Virtual Machines" in r["service_name"].split(";") and r["regions"] == "eastus2"


def test_b4_distinct_tracking_ids_stay_separate():
    # same timeline, but the second banner is a different message: no alias
    b1 = {"level": "Warning", "title": "Storage incident in Central US", "tracking_id": "1K80-N_8",
          "text": "Starting at 21:56 UTC on 18 Jul 2024, a subset of customers may experience issues with multiple Azure services in the Central US region."}
    b2 = {"level": "Information", "title": "Awareness - Virtual Machines", "tracking_id": "1VT1-LX0",
          "text": "We are aware of an issue that started on July 18, which resulted in customers experiencing unresponsiveness and startup failures on Windows machines using the CrowdStrike Falcon agent."}
    st = frozenset({("Virtual Machines", "centralus", "Warning")})
    th, per, find = ad.banner_threads([(ts("2024-07-19 06:00"), [b1], st), (ts("2024-07-19 09:00"), [b2], st)])
    assert find(per[0][0][0]) != find(per[1][0][0])


def test_b5_cross_referenced_banners_are_one_outage():
    cells, out = pipeline([("2022-08-30 12:00:01", "b5_20220830T120001"), ("2022-08-30 15:00:01", "b5_20220830T210001")])
    ubuntu = out[out["title"].str.contains("Ubuntu")]
    assert len(ubuntu) == 1
    assert {"Microsoft Sentinel", "Virtual Machines"} <= set(ubuntu.iloc[0]["service_name"].split(";"))
    assert (out["_rule"] == 3).sum() == 0


def test_s5_footnote_service_and_deterministic_output():
    r = ad.parse_dashboard((FX / "s5_20191021T190001.html").read_bytes())
    names = {s for s, _, _ in r["cells"]}
    assert "Azure DevOps" in names and not any(n.endswith("\u2020") for n in names)
    import subprocess, sys
    script = (
        "import sys; sys.path.insert(0, 'tests'); import test_azure_dashboard as t\n"
        "c, o = t.pipeline([('2018-05-31 08:00:01', 's6_20180406T130001'), ('2018-05-31 09:00:01', 's5_20180531T090001'),"
        " ('2018-05-31 10:00:01', 's6_20180406T130001')])\n"
        "print(c[['incident_id','regions','title','time_flags']].to_json()); print(o[['incident_id','regions','service_name','time_flags']].to_json())")
    outs = set()
    for seed in ("1", "2"):
        res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                             env={**__import__("os").environ, "PYTHONHASHSEED": seed}, cwd=Path(__file__).parent.parent)
        assert res.returncode == 0, res.stderr
        outs.add(res.stdout)
    assert len(outs) == 1


def test_s6_missed_hourly_poll_and_error_poll():
    # 11:00 shows AAD Warning, 12:00 missing from the archive, 13:00 Good
    base = [("2018-04-06 10:00:01", "s6_20180406T130001"), ("2018-04-06 11:00:01", "s6_20180406T110001")]
    for seq in (base + [("2018-04-06 13:00:01", "s6_20180406T130001")],
                base + [("2018-04-06 12:00:01", None), ("2018-04-06 13:00:01", "s6_20180406T130001")]):
        cells, out = pipeline(seq)
        r = cells.iloc[0]
        assert r["end_time"] == ts("2018-04-06 13:00:01")
        flags = r["time_flags"].split(";")
        assert flags[0] == "poll_2h" and "missed_poll" in flags and "poll_3h" not in flags
    # a regular 3-hourly batch is not a missed poll
    A = ("Storage", "eastus", "Warning")
    states = {"g": frozenset(), "a": frozenset({A})}
    ivs = ad.build_intervals(_snaps(["2021-01-01 00:00", "2021-01-01 03:00", "2021-01-01 06:00"], ["g", "a", "g"]), states)
    f = ad.build_rows(ad.group_incidents(ivs), []).iloc[0]["time_flags"].split(";")
    assert f[0] == "poll_3h" and "missed_poll" not in f
    # censored end: no poll_<n>h claim for the end
    ivs = ad.build_intervals(_snaps(["2021-01-01 00:00", "2021-01-01 03:00", "2021-01-01 12:00"], ["g", "a", "g"]), states)
    f = ad.build_rows(ad.group_incidents(ivs), []).iloc[0]["time_flags"].split(";")
    assert f[:2] == ["start_poll_3h", "end_censored"] and "snapshot_gap" in f


def test_s8_validation_never_time_matches_conflicting_tracking_ids():
    from cloud_rebuild.sources import azure_validate as av
    # 2024-07-19 18:00: CrowdStrike "Awareness - Virtual Machines" (1VT1-LX0), which states it is
    # separate from the Central US outage 1K80-N_8
    cells, out = pipeline([("2024-07-19 15:00:01", "s6_20180406T130001"), ("2024-07-19 18:00:01", "s8_20240719T180001"),
                           ("2024-07-19 21:00:01", "s6_20180406T130001")])
    assert "1VT1-LX0" in set(out["_banner_tids"])
    d = av._prep(out)
    known = {"incident_id": "Central US storage (1K80-N_8)", "start_time": ts("2024-07-18 21:40"),
             "end_time": ts("2024-07-19 22:00"), "regions": "centralus", "title": "Central US storage",
             "description": "", "_tracking_id": "1K80-N_8"}
    how, m = av.match(known, d)
    assert how == "none" and len(m) == 0
    crowd = {**known, "_tracking_id": "1VT1-LX0", "title": "Virtual Machines startup failures"}
    assert av.match(crowd, d)[0] == "tracking_id"
    # no tracking ID on the record: a time overlap without shared words is only a candidate
    anon = {**known, "_tracking_id": "", "title": "Storage outage"}
    assert av.match(anon, d)[0] in ("time_only", "none")


def test_r_b1_ambiguous_cells_join_the_region_outage():
    # 2018-10-16 France Central: at 15:00 two France Central banners -> 10 cells ambiguous; at 16:00 the
    # banner outage. One outage for the event.
    cells, out = pipeline([("2018-10-16 14:00:01", "r2_20181016T140001"), ("2018-10-16 15:00:01", "r2_20181016T150001"),
                           ("2018-10-16 16:00:02", "r2_20181016T160002"), ("2018-10-16 17:00:01", "r2_20181016T140001")])
    fc = out[out["regions"] == "francecentral"]
    assert len(fc) == 1 and fc.iloc[0]["_rule"] == 2
    assert "joined_ambiguous_cells" in fc.iloc[0]["time_flags"]
    assert fc.iloc[0]["title"].startswith("Azure Service Availability")
    assert (out["_rule"] == 3).sum() == 0


def test_r_b1_unattributed_same_start_shared_region_grouped():
    def r(service, cols, start):
        return {"service_name": service, "_cols": cols, "_codes": [], "start_time": ts(start),
                "end_time": ts(start) + pd.Timedelta(hours=2), "_cands": {}, "incident_id": service}
    left = ad.join_unattributed([r("A", ["West US"], "2018-01-01 01:00"), r("B", ["West US"], "2018-01-01 01:00"),
                                 r("C", ["East US"], "2018-01-01 01:00"), r("D", ["West US"], "2018-01-01 02:00")], [])
    assert sorted(sorted(x["service_name"] for x in g) for g in left) == [["A", "B"], ["C"], ["D"]]


def test_r_s2_banner_only_event():
    # 2022-02-21 15:00: Brazil South banner, no status icon changed
    cells, out = pipeline([("2022-02-21 12:00:01", "r2_20220221T120001"), ("2022-02-21 15:00:01", "r2_20220221T150001"),
                           ("2022-02-21 18:00:01", "r2_20220221T180001")])
    assert len(cells) == 0 and len(out) == 1
    r = out.iloc[0]
    assert "banner_only" in r["time_flags"] and r["regions"] == "brazilsouth" and r["location_source"] == "title"
    assert (r["start_time"], r["end_time"]) == (ts("2022-02-21 15:00:01"), ts("2022-02-21 18:00:01"))
    assert r["service_name"] == "" and r["_rule"] == 4


def test_r_s2_banner_without_region_has_location_none():
    b = {"level": "Warning", "title": "Azure Portal - Connectivity Issues", "tracking_id": "", "text": "Starting at 09:00 UTC"}
    cells = ad.build_rows([], [])
    out = ad.group_outages(cells, [(ts("2022-06-14 06:00"), [], frozenset()), (ts("2022-06-14 09:00"), [b], frozenset()),
                                   (ts("2022-06-14 12:00"), [], frozenset())])
    r = out.iloc[0]
    assert (r["regions"], r["location_source"], r["scope"]) == ("", "none", "unspecified")


def test_r_s3_clouds_and_banner_regions_split():
    # 2020-04-22: Managed Database services in UK South (public) and China North (China): two outages
    cells, out = pipeline([("2020-04-22 13:00:01", "r2_20200422T130001"), ("2020-04-22 14:00:01", "r2_20200422T140001"),
                           ("2020-04-22 15:00:01", "r2_20200422T150001")])
    assert sorted(out["regions"]) == ["chinanorth", "uksouth"]
    assert not (cells["regions"].str.contains("uksouth") & cells["regions"].str.contains("chinanorth")).any()
    assert ad.cloud_of("chinanorth") == "china" and ad.cloud_of("US Gov Non-Regional") == "gov" and ad.cloud_of("uksouth") == "public"
