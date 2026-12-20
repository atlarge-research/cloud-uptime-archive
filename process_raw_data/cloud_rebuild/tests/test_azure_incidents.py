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


# ---- final phase-2 review: real snapshots in tests/fixtures/azure_incidents ----
FXI = Path(__file__).parent / "fixtures" / "azure_incidents"


def _hist_posts(*names):
    from cloud_rebuild.sources import azure_status_history as ash
    from cloud_rebuild.sources import azure_common as ac
    items = []
    for n in names:
        for it in ac.parse_history_html((FXI / n).read_text(encoding="utf-8")):
            items.append(ash.item_dict(it))
    incs = [{"first_seen": pd.Timestamp("2019-01-01", tz="UTC"), "last_seen": pd.Timestamp("2019-01-01", tz="UTC"),
             "n_snapshots": 1, "tids": {it["tid"]} - {""}, "titles": [it["title"]], "item": it, "versions": []} for it in items]
    df = ash.build_rows(incs)
    df["_tracking_id"] = df["_tracking_id"].fillna("")
    return df


def _pir_post(name):
    best = pir.dedup(pd.concat([pir.load_posts(FXP)], ignore_index=True))
    from cloud_rebuild.sources import azure_common as ac
    it = ac.parse_history_html((FXI / name).read_text(encoding="utf-8"))[0]
    row = best.iloc[[0]].copy()
    for f in ("post_date", "title", "tracking_id", "text", "layout"):
        row[f] = [getattr(it, f)]
    row["key"] = it.tracking_id
    row["date_flags"] = [[]]
    df = pir.build_rows(row)
    return df


def _dash_seq(*snaps):
    import importlib, test_azure_dashboard as tad
    tad.FX = FXI  # fixtures of this module
    try:
        return _dash([(s, f"dash_{s.replace('-', '').replace(' ', 'T').replace(':', '')}") for s in snaps])
    finally:
        tad.FX = Path(__file__).parent / "fixtures" / "azure_dashboard"


def _build(posts, outs, imps):
    from cloud_rebuild.sources import azure_common as ac
    dash = pd.concat(outs, ignore_index=True)
    for c in ("_banner_tids", "_cand_tids", "_banner_text"):
        dash[c] = dash[c].fillna("")
    post_imp = schema.conform(ac.post_impacts(schema.conform(posts)), schema.IMPACT_COLUMNS)
    df, imp, stats = ai.build(posts, dash, pd.concat(imps, ignore_index=True), post_imp)
    out = schema.conform(df)
    assert schema.validate(out) == []
    imp = schema.conform(imp, schema.IMPACT_COLUMNS)
    assert schema.validate_impacts(imp, out) == []
    return df, imp


def test_blocker_banner_with_later_onset_and_other_cause_not_absorbed():
    # 1V2C-NZ0 (VM / Databricks, 10-29 23:40 - 10-30 06:15) must not get the West Europe Storage
    # outage of 10-30 12:00 ("Starting at 10:17 UTC ... caused by an underlying Storage incident");
    # that outage belongs to GKXC-PP8 "RCA - Storage - West Europe" (10:17 - 13:52)
    posts = _hist_posts("hist_20191110.html")
    c, o, i = _dash_seq("2019-10-30 11:00:01", "2019-10-30 12:00:01", "2019-10-30 13:00:01", "2019-10-30 14:00:01",
                        "2019-10-30 15:00:01")
    df, imp = _build(posts, [o], [i])
    by = df.set_index("title")
    vm = by.loc["RCA - Virtual Machines and Azure Databricks"]
    assert "dashboard_outage:" not in vm["time_flags"] and "westeurope" not in vm["regions"]
    st = df[(df["title"] == "RCA - Storage - West Europe") & (df["start_time"] == ts("2019-10-30 10:17"))].iloc[0]
    assert f"dashboard_outage:{o['incident_id'].iloc[0]}" in st["time_flags"]
    # evidence: the onset after the VM post ended disqualifies it
    p1 = posts[posts["title"] == "RCA - Virtual Machines and Azure Databricks"].iloc[0].to_dict()
    assert ai.evidence(p1, o.iloc[0].to_dict())[1] == "onset_outside_post_window"
    # with only the first, generic banner version ("West Europe - Investigating", no onset), the
    # outage's Virtual Machines cell (a downstream service) is still no evidence for the VM post
    c, o, i = _dash_seq("2019-10-30 11:00:01", "2019-10-30 12:00:01", "2019-10-30 15:00:01")
    assert ai.evidence(p1, o.iloc[0].to_dict())[0] < 1


def test_banner_body_evidence_matches():
    # Active Advisory banner body: "App Services service management operations ... starting 20:00 UTC"
    posts = _hist_posts("hist_20180126.html")
    c, o, i = _dash_seq("2018-01-23 19:00:01", "2018-01-23 20:00:01", "2018-01-23 21:00:01")
    df, imp = _build(posts, [o], [i])
    r = df[df["incident_id"] == "azure:2018-01-23:app-service-service-management-issues"].iloc[0]
    assert "matched_by_time" in r["time_flags"] and not (df["source"] == "azure_dashboard").any()
    # "Intermittent login issues" banner: "logging into the Azure Portal with a Microsoft account"
    posts = _hist_posts("hist_20190805.html")
    c, o, i = _dash_seq("2019-07-30 21:00:01", "2019-07-30 22:00:01", "2019-07-30 23:00:01")
    df, imp = _build(posts, [o], [i])
    assert "matched_by_time" in df.iloc[0]["time_flags"] and len(df) == 1


def test_declared_tracking_ids_join_the_three_cloud_outages():
    # 2022-11-02 Key Vault: banners YTGZ-1Z8 (Public), 7LHZ-1S0 (Gov), YTHP-180 (China); the PIR
    # YTGZ-1Z8 declares all three IDs for this incident
    post = _pir_post("YTGZ-1Z8.html")
    assert ai.declared_ids(post.iloc[0]["description"]) >= {"YTGZ-1Z8", "7LHZ-1S0", "YTHP-180"}
    post["_tracking_id"] = "YTGZ-1Z8"
    c, o, i = _dash_seq("2022-11-02 12:00:01", "2022-11-02 15:00:01", "2022-11-02 18:00:02", "2022-11-02 21:00:01")
    df, imp = _build(post, [o], [i])
    assert list(df["incident_id"]) == ["azure:YTGZ-1Z8"]  # no dashboard-only Key Vault rows left
    r = df.iloc[0]
    assert {"usgovvirginia", "chinanorth3", "westeurope"} <= set(r["regions"].split(";"))
    assert ai.post_clouds(r) >= {"public", "gov", "china"}


def test_matched_banner_without_cells_is_metadata_only():
    # Cognitive Services 2019-04-12: post regions West Europe + West Central US; the banner-only outage
    # (11:00 - 12:00) is recorded but does not replace the post's impact rows, regions or times
    posts = _hist_posts("hist_20190420.html")
    c, o, i = _dash_seq("2019-04-12 10:00:01", "2019-04-12 11:00:01", "2019-04-12 12:00:01")
    assert (o["_rule"] == 4).all()
    df, imp = _build(posts, [o], [i])
    r = df.iloc[0]
    assert "dashboard_outage:" in r["time_flags"] and r["regions"] == "westeurope;westcentralus"
    assert set(imp["evidence"]) == {"post"} and sorted(imp["region"]) == ["westcentralus", "westeurope"]
    assert imp["start_time"].min() == r["start_time"] and imp["end_time"].max() == r["end_time"]  # the post's own window


def test_alias_pointing_to_two_posts_attaches_to_neither():
    posts = _posts()
    a = posts[posts["incident_id"] == "azure:SM79-F88"].iloc[0]
    b = posts[posts["incident_id"] == "azure:ZLXD-HT8"].iloc[0]
    c1, o1, i1 = _dash([("2020-09-28 22:00:01", "s6_20180406T130001"), ("2020-09-29 00:00:01", "dash_20200929T000001"),
                        ("2020-09-29 01:00:01", "s6_20180406T130001")])
    o1 = o1.copy()
    o1["_banner_tids"] = "SM79-F88;ZLXD-HT8"  # one outage, an alias that is another post's own ID
    o1["_cand_tids"], o1["_banner_text"] = "", ""
    pm, om, possible = ai.match(posts, o1)
    oid = o1["incident_id"].iloc[0]
    assert oid not in om and not pm.get(a["incident_id"]) and not pm.get(b["incident_id"])
    assert possible[oid] == ["azure:SM79-F88", "azure:ZLXD-HT8"]


# ---- phase 3: review_url, source_id ----

def test_review_url_from_real_posts():
    from cloud_rebuild.sources import azure_common as ac
    posts = _posts()
    r = posts[posts["incident_id"] == "azure:SM79-F88"].iloc[0]  # "RCA - Authentication errors ..."
    assert bool(r["has_review"]) and r["review_url"] == "https://azure.status.microsoft/en-us/status/history/?trackingId=SM79-F88"
    ytgz = _pir_post("YTGZ-1Z8.html").iloc[0]  # "Post Incident Review (PIR) - ..."
    assert bool(ytgz["has_review"]) and ytgz["review_url"].endswith("?trackingId=YTGZ-1Z8")
    # an old RCA without tracking ID: has_review, but no event-specific link
    h = _hist_posts("hist_20191110.html")
    st = h[(h["title"] == "RCA - Storage - West Europe") & (h["start_time"] == ts("2019-10-30 10:17"))].iloc[0]
    assert bool(st["has_review"]) and st["review_url"] == "" and "review_url_generic" not in st["time_flags"]
    # status updates are no reviews
    m = _hist_posts("hist_20180126.html").iloc[0]  # "App Service - Service management issues"
    assert not bool(m["has_review"]) and m["review_url"] == ""
    assert ac.review_info("Preliminary Post Incident Review (PIR) - Azure Front Door", "", "KTY1-HW8") == (
        True, ac.HISTORY_URL + "?trackingId=KTY1-HW8", ["preliminary_review"])
    assert ac.review_info("South Central US - Preliminary RCA", "", "") == (True, "", ["preliminary_review"])
    assert ac.review_info("Mitigated - X", "What happened?\nWhat went wrong and why?\n...", "AB12-C34")[0]


def test_review_banner_on_dashboard_is_the_posts_review_not_a_new_outage():
    # 2019-09-26 04:00: banner "RCA - Azure Email Alerts" (impact 20:22 UTC 28 Aug - 01:35 UTC 29 Aug)
    c, o, i = _dash_seq("2019-09-26 03:00:01", "2019-09-26 04:00:01", "2019-09-26 05:00:01")
    r = o.iloc[0]
    assert bool(r["has_review"]) and r["review_url"] == ""
    assert (r["start_time"], r["end_time"]) == (ts("2019-08-28 20:22"), ts("2019-08-29 01:35"))
    assert r["time_source"] == "text" and "times_from_review_banner" in r["time_flags"]
    assert r["first_seen"] == ts("2019-09-26 04:00:01")
    assert set(i["evidence"]) == {"post"} and (i["start_time"] == ts("2019-08-28 20:22")).all()
    # with the post: one row, the post's own window and regions, banner recorded as metadata
    posts = _hist_posts("hist_email_alerts.html")
    df, imp = _build(posts, [o], [i])
    assert len(df) == 1
    p = df.iloc[0]
    assert "matched_by_review_window" in p["time_flags"] and f"dashboard_outage:{r['incident_id']}" in p["time_flags"]
    assert bool(p["has_review"]) and (p["start_time"], p["end_time"]) == (ts("2019-08-28 20:22"), ts("2019-08-29 01:35"))
    assert set(imp["evidence"]) == {"post"} and (imp["source_id"] == p["incident_id"]).all()


def test_impacts_have_source_ids():
    posts = _hist_posts("hist_20191110.html")
    c, o, i = _dash_seq("2019-10-30 11:00:01", "2019-10-30 12:00:01", "2019-10-30 13:00:01", "2019-10-30 14:00:01",
                        "2019-10-30 15:00:01")
    df, imp = _build(posts, [o], [i])
    assert (imp["source_id"] != "").all()
    cells = imp[imp["evidence"] == "dashboard_cell"]
    assert cells["source_id"].str.startswith("azure-dashboard-cell:").all()
    assert set(cells["source_id"]) <= set(c["incident_id"])
    post_rows = imp[imp["evidence"] == "post"]
    assert (post_rows["source_id"] == post_rows["incident_id"]).all()
