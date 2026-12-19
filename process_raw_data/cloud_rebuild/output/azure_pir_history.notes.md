# azure_pir_history

Azure status history as pulled once from the history API (`cloud_rebuild/sources/azure_pir_history.py`).

## Input and coverage
- Nov 2024 pull: `azure_descriptions.parquet` (127 rows) + 13 raw pages `azure history data/`;
  May 2025 pull: `upto_may_2025/azure_provider.parquet` (108 rows) + 11 raw pages `azure history 2025/`.
  The stage fails if an input is missing, if a raw page has a post block that was not read, or if a
  parquet row does not give exactly one post: all 470 posts from the 26 inputs are read.
- Deduplicated by tracking ID (all 132 posts have one): May 2025 before Nov 2024 (later text), raw
  page before parquet row of the same pull (the old-layout parquet rows carry no post date). 103 posts
  are in both pulls, 24 only in Nov 2024 (the May 2025 pull stops at May 2020), 5 only in May 2025.
- 132 incidents, start 2019-11-20 - 2025-03-18. By start year: 2019: 4, 2020: 37, 2021: 32, 2022: 24,
  2023: 13, 2024: 14, 2025: 4, no start: 4.

## Rules
Same parsing as azure_status_history (`azure_common`): title without tracking ID; times from the
impact section with the same rules and flags (customer-impact headings first, "and until", one-sided
dates, several windows, explicit end phrases, CST only when defined); regions title-first with
body corrections / count extensions; same scope rules incl. `cloud_wide`. `incident_id` =
`azure:<tracking ID>`. first_seen/last_seen are empty (no snapshots).

## Quality
- 4 without start (CrowdStrike 2024-07-19 has no time in the text; 3 Azure China posts with plain
  "CST"); 2 more without end (start-only sentences: 0MMR-5V0, ZKP4-NSG).
- Fixed by the review: 7SHM-P88 "Between 08:00 UTC and until 13:20 UTC" now ends 13:20; QS3K-BPZ
  ("... Azure Databricks in 3 regions") now has westus;westus2;southcentralus (multi_region);
  HVZN-VB0 / V_BH-7DZ ("Azure China regions") are multi_region (`cloud_wide`), not regional.
- location_source: title 47, text 18, none 67. scope: regional 44, multi_region 27, global 4,
  unspecified 57.
- The 37 incidents also in azure_status_history have identical start, end and regions there.

## Comparison with azure_status_history (overlap periods; by tracking ID, a time match only where the
history post has no tracking ID)
- Nov 2019 - Apr 2020: 22 history incidents, 18 in the PIR list; 20 PIR incidents, 18 in the history
  snapshots (PIR list starts 2019-11-20).
- Jul 2024 - Apr 2025: 19 history incidents, 18 in the PIR list (missing: CMT9-L_0, a 2025-02-26
  "Mitigated" statement); 15 PIR incidents, all 15 in the history snapshots.
- Where both exist the two lists are close (since Sep 2019 the history page mostly holds posts that
  get an RCA/PIR). Before Nov 2019 the history page had many more posts per year (2018: 88) than the
  PIR list has later (13 - 37 per year), and the PIR list is a later, curated export. Kept separate;
  do not count the two together. For May 2020 - Jun 2024 this is the only Azure text source.

## Comparison with azure_dashboard (outages) and known incidents
- Matching (azure_validate.match): exact tracking ID (incl. dashboard aliases) first; else time
  overlap ±1 h with the dashboard bounds, never with an outage carrying a different tracking ID,
  sharing a region when both have regions; "supported" when services/title words agree, otherwise
  only a time-overlap candidate.
- Per year (tracking ID / supported / time-only candidate / none): 2019 0/2/1/1, 2020 0/21/1/15,
  2021 0/21/0/11, 2022 1/17/1/5, 2023 10/0/0/3, 2024 9/0/0/5, 2025 2/0/0/2. Banners carry tracking IDs
  from 2022 on.
- Known incidents: SM79-F88 (2020-09-28), LN01-P8Z (2021-03-15), NMB2-ND0 (2022-06-07), VSG1-B90
  (2023-01-25), VN11-JD8 (2023-02-07), 1K80-N_8 (2024-07-18), PLP3-1W8 (2025-01-08) match to the minute.
  YKYN-BWZ (Oct 2025) is after the pulls. The list calls SM79-F88/LN01-P8Z/VSG1-B90 global; the posts
  do not say so explicitly, so scope is unspecified or derived from the regions named.

## Limitations
- One-off pulls: no first/last seen, no edit history; only the posts the API still listed (PIR
  archive), so smaller incidents of 2020-2024 that never got a PIR are not here.
