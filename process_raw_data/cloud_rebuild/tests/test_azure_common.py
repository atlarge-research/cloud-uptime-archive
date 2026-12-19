import datetime as dt

import pytest

from cloud_rebuild.sources import azure_common as ac

UTC = dt.timezone.utc


def T(*a):
    return dt.datetime(*a, tzinfo=UTC)


@pytest.mark.parametrize(
    "text, ref, start, end, flags",
    [
        ("Between 03:30 and 15:20 UTC on 19 Apr 2019, customers", None, T(2019, 4, 19, 3, 30), T(2019, 4, 19, 15, 20), set()),
        ("Between 22:10 on 28 Mar 2019 and 03:23 UTC on 29 Mar 2019", None, T(2019, 3, 28, 22, 10), T(2019, 3, 29, 3, 23), set()),
        ("Between 02:48 UTC and 04:52 UTC on 04 Dec 2018,", None, T(2018, 12, 4, 2, 48), T(2018, 12, 4, 4, 52), set()),
        # CST defined as UTC+8 in the text; the second CST inherits it
        ("Between 21:03 CST (UTC+8) on 05 Mar 2020 and 16:03 CST on 06 Mar 2020, a subset", None,
         T(2020, 3, 5, 13, 3), T(2020, 3, 6, 8, 3), {"converted_tz"}),
        # plain CST: ambiguous, no time
        ("Between 08:00 and 21:30 CST on 5 September 2024, customers in Azure China", None, None, None, {"ambiguous_tz_CST"}),
        ("Starting at 12:30 CST (China Standard Time) on 22 October 2024, Microsoft", None, T(2024, 10, 22, 4, 30), None,
         {"no_end_in_text", "converted_tz"}),
        ("Starting at 14:00 UTC on 12 Mar 2019 a subset", None, T(2019, 3, 12, 14, 0), None, {"no_end_in_text"}),
        # dot separator, approximately, missing year -> year of the post
        ("Between approximately 10.18 UTC and 11.30 UTC on 19 Apr, customers", dt.date(2019, 4, 20),
         T(2019, 4, 19, 10, 18), T(2019, 4, 19, 11, 30), {"approximate", "year_from_post"}),
        # post in January about late December
        ("Between 23:00 and 23:50 UTC on 30 Dec, customers", dt.date(2019, 1, 3),
         T(2018, 12, 30, 23, 0), T(2018, 12, 30, 23, 50), {"year_from_post"}),
        # year only on the second date
        ("Between 23:00 UTC on 31 Dec and 01:00 UTC on 01 Jan 2019", None, T(2018, 12, 31, 23, 0), T(2019, 1, 1, 1, 0), set()),
        # one date after both times, end clock earlier: crosses midnight, date is the end date
        ("Between 22:10 and 03:23 UTC on 29 Mar 2019", None, T(2019, 3, 28, 22, 10), T(2019, 3, 29, 3, 23), {"crosses_midnight"}),
        # US zones: fixed offsets
        ("Between 09:00 PST and 11:00 PST on 3 January 2019", None, T(2019, 1, 3, 17, 0), T(2019, 1, 3, 19, 0), {"converted_tz"}),
        ("Between 22:00 EST on 24 Jan 2020 and 08:15 EST on 25 Jan 2020, customers", None,
         T(2020, 1, 25, 3, 0), T(2020, 1, 25, 13, 15), {"converted_tz"}),
        ("Between 14:12 EST on and 19:10 EST on 30 Jan 2020, customers", None,
         T(2020, 1, 30, 19, 12), T(2020, 1, 31, 0, 10), {"converted_tz"}),
        ("Starting at 07:28 EST on 27 Feb 2019 customers", None, T(2019, 2, 27, 12, 28), None, {"no_end_in_text", "converted_tz"}),
        ("Between 02:24 (approx.) and 06:20 UTC on 10 Jun 2018, a subset", None, T(2018, 6, 10, 2, 24), T(2018, 6, 10, 6, 20), {"approximate"}),
        ("Between as early as 09:00 UTC on 05 Sept 2018 and as late as 05:50 UTC on 10 Sept 2018, a", None,
         T(2018, 9, 5, 9, 0), T(2018, 9, 10, 5, 50), {"approximate"}),
        ("Start time 14:10, mitigation time 17:20 UTC on 18 Feb 2019. Customers", None, T(2019, 2, 18, 14, 10), T(2019, 2, 18, 17, 20), set()),
        ("At 14:20 UTC on November 27th, the Azure MFA service", dt.date(2018, 11, 27), T(2018, 11, 27, 14, 20), None,
         {"year_from_post", "no_end_in_text"}),
        ("Between 17:40 UTC on 09/05/2018 and 01:00 UTC on 09/06/2018", None, T(2018, 9, 5, 17, 40), T(2018, 9, 6, 1, 0), set()),
        # two windows
        ("Between 13:37 and 16:52 UTC on 18 March, and again between 23:20 UTC on 18 March and 00:30 UTC on 19 March, 2025, a",
         dt.date(2025, 3, 18), T(2025, 3, 18, 13, 37), T(2025, 3, 19, 0, 30), {"multiple_windows"}),
        ("Between 02:45 to 3:28 UTC and 11:53 to 13:30 UTC on April 26, 2018, customers", None,
         T(2018, 4, 26, 2, 45), T(2018, 4, 26, 13, 30), {"multiple_windows"}),
        # no time zone -> nothing
        ("Starting at 18:44 on 26 December 2024, a power incident", None, None, None, {"no_timezone"}),
        ("Engineers are investigating.", None, None, None, {"no_time_in_text"}),
    ],
)
def test_parse_impact_times(text, ref, start, end, flags):
    r = ac.parse_impact_times(text, ref)
    assert r.start == start
    assert r.end == end
    assert flags <= set(r.flags), r.flags


def test_time_fields_continuation_window():
    text = ("Summary of impact: Between 11:45 and 13:58 UTC on 30 July 2024, a subset of customers. "
            "From 13:58 to 19:43 UTC, a smaller set of customers continued to observe timeouts.")
    tf = ac.time_fields(text, dt.date(2024, 7, 30))
    assert tf["start_time"] == T(2024, 7, 30, 11, 45)
    assert tf["end_time"] == T(2024, 7, 30, 19, 43)
    assert "extended_window" in tf["time_flags"]


def test_split_title_tracking_id_never_in_location():
    t, tid = ac.split_title("Networking Issue in South Central US (Tracking ID DMP0-HT8)")
    assert (t, tid) == ("Networking Issue in South Central US", "DMP0-HT8")
    t, tid = ac.split_title("Virtual Machines - West Europe (Tracking ID DMP0-1T8) - Mitigated")
    assert tid == "DMP0-1T8" and "Tracking" not in t and "DMP0" not in t
    lf = ac.location_fields(t, "")
    assert lf["regions"] == "westeurope" and "DMP0" not in lf["location_raw"]


def test_title_key_merges_rca_and_status():
    assert ac.title_key("Storage - West US 2 - Mitigated") == ac.title_key("RCA - Storage - West US 2")
    assert ac.title_key("Automation - West Europe | Mitigated") == ac.title_key("Automation - West Europe")
    assert (ac.title_key("Preliminary Post Incident Review (PIR) – Azure Front Door – Connectivity issues in multiple regions")
            == ac.title_key("Post Incident Review (PIR) – Azure Front Door – Connectivity issues in multiple regions"))


@pytest.mark.parametrize(
    "text, codes",
    [
        ("Virtual Network - UK South and UK West", ["uksouth", "ukwest"]),
        ("Storage - West US 2", ["westus2"]),
        ("Networking in West US", ["westus"]),
        ("Multiple Services - North Central US", ["northcentralus"]),
        ("Issues - Australia East/Southeast", ["australiaeast", "australiasoutheast"]),
        ("Service Management Operations - West/North Europe", ["westeurope", "northeurope"]),
        ("IPv4 addressing - West and South India", ["westindia", "southindia"]),
        ("RCA - USGov Iowa - Service Availability", ["usgoviowa"]),
        ("China North 3 and China East 2", ["chinanorth3", "chinaeast2"]),
        ("Networking issues impacting Azure Services in East US2", ["eastus2"]),
        ("Multiple Services - South East Asia - Mitigated", ["southeastasia"]),
        ("Azure China - Service Management", []),
    ],
)
def test_find_regions(text, codes):
    assert [c for c, _ in ac.find_regions(text)] == codes


def test_region_code_headers():
    assert ac.region_code(ac.clean_header("*Non-Regional")) is None
    assert ac.region_code(ac.clean_header("\u2021West US 3")) == "westus3"
    assert ac.region_code(ac.clean_header("Germany West Central (Public)")) == "germanywestcentral"
    assert ac.region_code(ac.clean_header("Germany Central (Sovereign)")) == "germanycentral"
    assert ac.region_code("Australien, Südosten") == "australiasoutheast"
    assert ac.region_code("US Gov Virginia") == "usgovvirginia"


def test_location_scope_rules():
    # one region in the title -> regional
    assert ac.location_fields("Storage - West US 2", "")["scope"] == "regional"
    # one region only in the text -> unspecified (the text does not say impact was limited to it)
    lf = ac.location_fields("Azure DevOps", "a subset of customers in South Central US")
    assert (lf["regions"], lf["location_source"], lf["scope"]) == ("southcentralus", "text", "unspecified")
    # explicit wording
    assert ac.location_fields("Azure Data Factory - Multiple Regions", "")["scope"] == "multi_region"
    lf = ac.location_fields("MFA", "the MFA service experienced an outage that impacted customers worldwide.")
    assert (lf["regions"], lf["location_source"], lf["scope"]) == ("", "none", "global")
    assert ac.location_fields("Azure Portal", "customers may have had issues")["scope"] == "unspecified"
