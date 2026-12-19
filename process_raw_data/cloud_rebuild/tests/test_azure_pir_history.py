import datetime as dt
from pathlib import Path

import pandas as pd

from cloud_rebuild import schema
from cloud_rebuild.sources import azure_pir_history as pir

FX = Path(__file__).parent / "fixtures" / "azure_pir_history"


def test_load_dedup_build():
    posts = pir.load_posts(FX)
    # 4 posts on the May 2025 page, 2 May 2025 parquet rows, 2 on the Nov 2024 page, 2 Nov 2024 parquet rows
    assert len(posts) == 10
    best = pir.dedup(posts)
    assert best["key"].is_unique
    # SM79-F88 is on both pulls; the later pull (raw page, old layout) wins
    sm = best[best["key"] == "SM79-F88"].iloc[0]
    assert sm["pull"] == "2025-05" and sm["layout"] == "old" and sm["pulls"] == "2024-11;2025-05"
    assert sm["post_date"] == dt.date(2020, 9, 28)
    # parquet rows of the old layout have no post date
    psm = best[best["key"] == "PSM0-BQ8"].iloc[0]
    assert pd.isna(psm["post_date"])
    df = pir.build_rows(best)
    out = schema.conform(df)
    assert schema.validate(out) == []
    r = df[df["incident_id"] == "azure:SM79-F88"].iloc[0]
    assert r["start_time"] == pd.Timestamp("2020-09-28 21:25", tz="UTC")
    assert r["end_time"] == pd.Timestamp("2020-09-29 00:23", tz="UTC")
    assert "Tracking" not in r["title"]
    p = df[df["incident_id"] == "azure:PSM0-BQ8"].iloc[0]
    assert p["start_time"] == pd.Timestamp("2024-11-13 01:13", tz="UTC")
    assert "no_post_date" in p["time_flags"]
    z = df[df["incident_id"] == "azure:ZLXD-HT8"].iloc[0]
    assert z["title"] == "RCA - Azure Resource Manager - Issues accessing Azure resources via ARM"
    assert (z["start_time"], z["end_time"]) == (pd.Timestamp("2020-10-19 19:07", tz="UTC"), pd.Timestamp("2020-10-19 22:20", tz="UTC"))


def test_missing_input_and_unread_post_blocks_raise(tmp_path):
    import shutil
    import pytest
    shutil.copytree(FX, tmp_path / "p")
    (tmp_path / "p" / "upto_may_2025" / "azure_provider.parquet").unlink()
    with pytest.raises(ValueError, match="missing"):
        pir.load_posts(tmp_path / "p")
    shutil.rmtree(tmp_path / "p")
    shutil.copytree(FX, tmp_path / "p")
    page = tmp_path / "p" / "azure history 2025" / "azure_hist_10.html"
    html = page.read_text(encoding="utf-8")
    # an old-layout post whose title element changed: the block is there but cannot be read
    i = html.index('<h3 class="text-heading4">')
    page.write_text(html[:i] + '<h4 class="text-heading4">' + html[i + len('<h3 class="text-heading4">'):], encoding="utf-8")
    with pytest.raises(ValueError, match="post blocks"):
        pir.load_posts(tmp_path / "p")
