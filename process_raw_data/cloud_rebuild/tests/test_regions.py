"""Checks for cloud_rebuild/data/regions.csv (region -> metro / subdivision / country)."""

from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "cloud_rebuild" / "data" / "regions.csv"
OUTPUT = ROOT / "output"
COLUMNS = ["provider", "region", "display_name", "metro", "subdivision", "country", "source_url"]
OFFICIAL = ("https://docs.aws.amazon.com/", "https://docs.amazonaws.cn/", "https://learn.microsoft.com/",
            "https://azure.microsoft.com/", "https://cloud.google.com/", "https://status.cloud.google.com/")


@pytest.fixture(scope="module")
def regions():
    return pd.read_csv(CSV, dtype=str, keep_default_na=False)


@pytest.fixture(scope="module")
def by_key(regions):
    return regions.set_index(["provider", "region"])


def output_codes():
    """(provider, region) pairs used in the regions column of output/*.parquet."""
    codes = set()
    for f in sorted(OUTPUT.glob("*.parquet")):
        cols = pd.read_parquet(f, columns=None).columns
        col = "regions" if "regions" in cols else ("region" if "region" in cols else None)
        if col is None:
            continue
        df = pd.read_parquet(f, columns=["provider", col])
        for p, v in zip(df["provider"], df[col].fillna("")):
            codes.update((p, r) for r in str(v).split(";") if r)
    return codes


def test_columns_and_values(regions):
    assert list(regions.columns) == COLUMNS
    assert set(regions["provider"]) == {"aws", "azure", "gcp"}
    assert (regions["region"] != "").all() and (regions["display_name"] != "").all()
    assert regions["source_url"].str.startswith(OFFICIAL).all()
    # no country suffix in metro, no stray whitespace
    for c in ["region", "display_name", "metro", "subdivision", "country"]:
        assert (regions[c] == regions[c].str.strip()).all(), c
    assert not regions["metro"].str.contains(r",\s*(?:USA|US|Germany|Japan|India)$").any()


def test_no_duplicates(regions):
    assert not regions.duplicated(["provider", "region"]).any()


def test_country_and_subdivision_codes(regions):
    c = regions["country"]
    assert c[c != ""].str.fullmatch(r"[A-Z]{2}").all()
    s = regions[regions["subdivision"] != ""]
    assert s["subdivision"].str.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}").all()
    # subdivision belongs to the row's country
    assert (s["subdivision"].str[:2] == s["country"]).all()
    # a subdivision is only given when a place below country level is stated
    assert (regions.loc[regions["subdivision"] != "", "metro"] != "").all()


def test_every_output_region_is_listed(by_key):
    codes = output_codes()
    if not codes:
        pytest.skip("no output/*.parquet with regions")
    missing = sorted(codes - set(by_key.index))
    assert not missing, missing


def test_colocated_subdivision(by_key):
    va = [("aws", "us-east-1"), ("azure", "eastus"), ("azure", "eastus2"), ("gcp", "us-east4"),
          ("aws", "us-standard"), ("azure", "usgovvirginia")]
    assert {by_key.loc[k, "subdivision"] for k in va} == {"US-VA"}
    fra = [("aws", "eu-central-1"), ("azure", "germanywestcentral"), ("gcp", "europe-west3")]
    assert {by_key.loc[k, "subdivision"] for k in fra} == {"DE-HE"}
    assert {by_key.loc[k, "metro"] for k in fra} == {"Frankfurt"}
    # Ireland: providers only state the country
    for k in [("aws", "eu-west-1"), ("azure", "northeurope")]:
        assert by_key.loc[k, ["metro", "subdivision", "country"]].tolist() == ["", "", "IE"]
    tokyo = [("aws", "ap-northeast-1"), ("gcp", "asia-northeast1")]
    assert {by_key.loc[k, "subdivision"] for k in tokyo} == {"JP-13"}
    # Iowa: Azure Central US (state only) and GCP us-central1 (Council Bluffs)
    assert by_key.loc[("azure", "centralus"), "metro"] == "Iowa"
    assert by_key.loc[("gcp", "us-central1"), "metro"] == "Council Bluffs"
    assert {by_key.loc[k, "subdivision"] for k in [("azure", "centralus"), ("gcp", "us-central1")]} == {"US-IA"}


def test_colocated_metro(by_key):
    assert {by_key.loc[k, "metro"] for k in [("aws", "us-east-1"), ("gcp", "us-east4")]} == {"Northern Virginia"}
    assert by_key.loc[("azure", "eastus"), "metro"] == "Virginia"  # Azure states only the state
    assert {by_key.loc[k, "metro"] for k in [("aws", "eu-west-2"), ("azure", "uksouth"), ("gcp", "europe-west2")]} == {"London"}
    assert {by_key.loc[k, "metro"] for k in [("aws", "ap-southeast-1"), ("azure", "southeastasia"),
                                             ("gcp", "asia-southeast1")]} == {"Singapore"}


def test_multi_regions(by_key):
    for code in ["us", "eu", "asia", "europe", "global", "nam5", "eur3", "asia1"]:
        assert by_key.loc[("gcp", code), "metro"] == ""
        assert by_key.loc[("gcp", code), "subdivision"] == ""
    assert by_key.loc[("gcp", "us"), "country"] == "US"
    for code in ["eu", "asia", "europe", "global", "eur3", "eur5", "asia1", "nam-eur-asia1"]:
        assert by_key.loc[("gcp", code), "country"] == ""


def test_legacy_codes(by_key):
    assert by_key.loc[("aws", "us-standard"), "country"] == "US"
    for code in ["germanycentral", "germanynortheast"]:
        assert by_key.loc[("azure", code), "country"] == "DE"
    # official lists have no physical location for Azure China / DoD regions
    for code in ["chinaeast", "chinanorth3", "usdodeast"]:
        assert by_key.loc[("azure", code), "metro"] == ""


def test_gazetteer_codes_listed(by_key):
    """Region codes the source modules can emit (their gazetteers) should be in the table."""
    pytest.importorskip("cloud_rebuild.sources.aws_common")
    from cloud_rebuild.sources import aws_common, gcp_common
    keys = set(by_key.index)
    assert not sorted({("aws", r) for r in aws_common.REGIONS} - keys)
    gcp_missing = sorted({("gcp", r) for r in gcp_common.GCP_REGIONS} - keys)
    # us-east7 / us-west8 are in the GCP gazetteer but not in any official region list
    assert {r for _, r in gcp_missing} <= {"us-east7", "us-west8"}, gcp_missing
