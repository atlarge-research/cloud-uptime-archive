"""Phase 2: severity / precision / impacts, and the combined azure_incidents file (real fixtures)."""

import sys
from pathlib import Path

import pandas as pd

from cloud_rebuild import schema
from cloud_rebuild.sources import azure_dashboard as ad
from cloud_rebuild.sources import azure_incidents as ai
from cloud_rebuild.sources import azure_pir_history as pir

sys.path.insert(0, str(Path(__file__).parent))
from test_azure_dashboard import pipeline, ts  # noqa: E402

FXP = Path(__file__).parent / "fixtures" / "azure_pir_history"


def _posts():
    best = pir.dedup(pir.load_posts(FXP))
    df = pir.build_rows(best)
    return df


def _dash(seq):
    cells, out = pipeline(seq)
    imp = schema.conform(ad.cell_impacts(cells, out), schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, schema.conform(out)) == []
    return cells, out, imp


def test_dashboard_severity_precision_and_cell_impacts():
    # 2025-01-09 East US 2 (8LS6-1B8 -> PLP3-1W8): Warning cells, 3-hourly polling
    cells, out, imp = _dash([("2025-01-09 12:00:01", "b4_20250109T120001"), ("2025-01-09 15:00:01", "b4_20250109T150001")])
    o = out.iloc[0]
    assert (o["severity_raw"], o["severity"]) == ("Warning", "degraded")
    assert pd.isna(o["start_precision_min"])  # first snapshot of the fixture: no previous poll
    assert pd.isna(o["end_precision_min"])    # still shown at the end of the fixture: censored
    vm = imp[(imp["service"] == "Virtual Machines") & (imp["region"] == "eastus2")]
    assert len(vm) == 1 and vm.iloc[0]["evidence"] == "dashboard_cell" and vm.iloc[0]["severity"] == "degraded"
    # AAD 2020-09-28: Non-Regional column -> region ""; hourly bounds -> 60 min
    cells, out, imp = _dash([("2020-09-28 23:00:02", "s6_20180406T130001"), ("2020-09-29 00:00:01", "dash_20200929T000001"),
                             ("2020-09-29 01:00:01", "s6_20180406T130001")])
    o = out.iloc[0]
    assert (o["start_precision_min"], o["end_precision_min"]) == (60, 60)
    assert list(imp["region"]) == [""] and list(imp["service"]) == ["Azure Active Directory"]


def test_severity_mapping_is_documented_levels():
    assert ad.SEVERITY == {"Information": "informational", "Warning": "degraded", "Error": "outage", "Critical": "outage"}


def test_posts_have_minute_precision_and_post_impacts():
    posts = _posts()
    r = posts[posts["incident_id"] == "azure:SM79-F88"].iloc[0]
    assert (r["severity"], r["start_precision_min"], r["end_precision_min"]) == ("", 1, 1)
    out = schema.conform(posts)
    from cloud_rebuild.sources import azure_common as ac
    imp = schema.conform(ac.post_impacts(out), schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, out) == []
    assert set(imp["evidence"]) == {"post"}


def test_azure_incidents_time_match_tracking_id_and_dashboard_only():
    posts = _posts()
    posts["first_seen"] = pd.NaT
    # AAD 2020-09-28 outage (no tracking ID on the 2020 dashboard) + East US 2 (PLP3-1W8) outages
    c1, o1, i1 = _dash([("2020-09-28 22:00:01", "s6_20180406T130001"), ("2020-09-29 00:00:01", "dash_20200929T000001"),
                        ("2020-09-29 01:00:01", "s6_20180406T130001")])
    c2, o2, i2 = _dash([("2025-01-09 12:00:01", "b4_20250109T120001"), ("2025-01-09 15:00:01", "b4_20250109T150001")])
    dash = pd.concat([o1, o2], ignore_index=True)
    dash_imp = pd.concat([i1, i2], ignore_index=True)
    from cloud_rebuild.sources import azure_common as ac
    post_imp = schema.conform(ac.post_impacts(schema.conform(posts)), schema.IMPACT_COLUMNS)
    df, imp, stats = ai.build(posts, dash, dash_imp, post_imp)
    out = schema.conform(df)
    assert schema.validate(out) == []
    imp = schema.conform(imp, schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, out) == []
    # SM79-F88 (Authentication errors, 21:25 - 00:23) <- AAD dashboard outage, by time
    r = out[out["incident_id"] == "azure:SM79-F88"].iloc[0]
    flags = r["time_flags"].split(";")
    assert "matched_by_time" in flags and "severity_from_dashboard" in flags and r["severity"] == "degraded"
    assert any(f.startswith("dashboard_outage:azure-dashboard:azure-active-directory:") for f in flags)
    assert (r["start_time"], r["end_time"]) == (ts("2020-09-28 21:25"), ts("2020-09-29 00:23"))  # own times
    assert set(imp.loc[imp["incident_id"] == "azure:SM79-F88", "evidence"]) == {"dashboard_cell"}
    # PLP3-1W8 has no post in these fixtures: dashboard-only row
    d = out[out["incident_id"] == "azure-dashboard:PLP3-1W8"].iloc[0]
    assert d["source"] == "azure_dashboard" and "dashboard_only" in d["time_flags"]
    # a post with that tracking ID would get the outage by tracking ID
    p2 = pd.concat([posts, posts[posts["incident_id"] == "azure:ZLXD-HT8"].assign(
        incident_id="azure:PLP3-1W8", _tracking_id="PLP3-1W8", regions="", location_source="none",
        scope="unspecified", start_time=ts("2025-01-08 22:31"), end_time=ts("2025-01-11 00:44"))], ignore_index=True)
    df, imp, stats = ai.build(p2, dash, dash_imp, post_imp)
    r = df[df["incident_id"] == "azure:PLP3-1W8"].iloc[0]
    assert "dashboard_outage:azure-dashboard:PLP3-1W8" in r["time_flags"] and "matched_by_time" not in r["time_flags"]
    assert r["regions"] == "eastus2" and r["location_source"] == "dashboard_cell" and "regions_from_dashboard" in r["time_flags"]
    assert stats["by_tracking_id"] == 1


def test_several_candidates_give_possible_match():
    posts = _posts()
    a = posts[posts["incident_id"] == "azure:SM79-F88"].iloc[0]
    twin = pd.DataFrame([dict(a, incident_id="azure:TWIN-000", _tracking_id="TWIN-000")])
    posts = pd.concat([posts, twin], ignore_index=True)
    c1, o1, i1 = _dash([("2020-09-28 22:00:01", "s6_20180406T130001"), ("2020-09-29 00:00:01", "dash_20200929T000001"),
                        ("2020-09-29 01:00:01", "s6_20180406T130001")])
    pm, om, possible = ai.match(posts, o1)
    oid = o1["incident_id"].iloc[0]
    assert oid not in om and possible[oid] == ["azure:SM79-F88", "azure:TWIN-000"]
