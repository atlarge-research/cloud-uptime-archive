# azure_pir_history

Azure status history as pulled once from the history API (`cloud_rebuild/sources/azure_pir_history.py`).

## Input and coverage
- Nov 2024 pull: `azure_descriptions.parquet` (127 rows) + 13 raw pages `azure history data/`;
  May 2025 pull: `upto_may_2025/azure_provider.parquet` (108 rows) + 11 raw pages `azure history 2025/`.
  470 posts read in total, both layouts (the parquet rows of the old layout carry no post date; the
  raw pages do).
- Deduplicated by tracking ID (all 132 posts have one): May 2025 before Nov 2024 (later text), raw
  page before parquet row of the same pull. 103 posts are in both pulls, 24 only in Nov 2024 (the May
  2025 pull stops at May 2020), 5 only in May 2025 (2025 posts).
- 132 incidents, start 2019-11-20 - 2025-03-18. By start year: 2019: 4, 2020: 37, 2021: 32, 2022: 24,
  2023: 13, 2024: 14, 2025: 4, no start: 4.

## Rules
Same parsing as azure_status_history (`azure_common`): title without tracking ID, times from the
impact paragraph (time_source=text, same flags), regions from title then impact paragraph, same scope
rules. `incident_id` = `azure:<tracking ID>`. first_seen/last_seen are empty (no snapshots).

## Quality
- 4 without start (CrowdStrike 2024-07-19 has no time in the text; 3 Azure China posts with plain
  "CST"); 4 more without end (start-only sentences, e.g. VVTQ-J98 "Starting at approximately 10:30 UTC").
- location_source: title 48, text 17, none 67. scope: regional 46, multi_region 23, global 4,
  unspecified 59.
- Spot-checked 10 incidents against their text: times and regions consistent.

## Comparison with azure_status_history (overlap periods)
- Nov 2019 - Apr 2020: 22 history incidents, 18 in the PIR list; 20 PIR incidents, 18 in the history
  snapshots (PIR list starts 2019-11-20).
- Jul 2024 - Apr 2025: 19 history incidents, 18 in the PIR list (missing: CMT9-L_0, a 2025-02-26
  "Mitigated" statement); 15 PIR incidents, all 15 in the history snapshots.
- So where both exist the two are close to the same list (the history page since Sep 2019 mostly
  holds posts that get an RCA/PIR). But before Nov 2019 the history page had many more posts per year
  (2018: 90) than the PIR list has per year later (13 - 37), and the PIR list is a later, curated
  export. Kept as a separate source; do not count the two together. For May 2020 - Jun 2024 this is
  the only Azure text source.
- Times of incidents present in both are identical (same text).

## Comparison with azure_dashboard and known incidents
- PIR incidents with an overlapping dashboard incident (±1 h, sharing a region when both have
  regions): 2020 22/37, 2021 21/32, 2022 18/24, 2023 9/13, 2024 8/14. Tracking IDs also appear in the
  dashboard banners from 2022 on (23 PIR tracking IDs found there).
- Known incidents: SM79-F88 (2020-09-28), LN01-P8Z (2021-03-15), NMB2-ND0 (2022-06-07), VSG1-B90
  (2023-01-25), VN11-JD8 (2023-02-07), 1K80-N_8 (2024-07-18), PLP3-1W8 (2025-01-08) match to the minute.
  YKYN-BWZ (Oct 2025) is after the pulls. The known list calls SM79-F88/LN01-P8Z/VSG1-B90 global; the
  posts do not say so explicitly, so scope is unspecified or derived from the regions named.

## Limitations
- One-off pulls: no first/last seen, no history of edits; the API returned only the posts it still
  listed (PIR archive), so smaller incidents of 2020-2024 that never got a PIR are not here.
