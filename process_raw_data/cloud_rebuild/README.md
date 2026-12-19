# Cloud rebuild

Rebuilds the public-cloud (AWS, Azure, GCP) incident data of the Cloud Uptime Archive
from the raw status-page snapshots, replacing the `*_fixed_infra_cloud.parquet` files.

## Running

The raw archive lives on node4. `scripts/node4.sh` syncs this folder to node4 and runs a
command there in a uv environment (Python 3.12), then copies `output/` back:

```sh
scripts/node4.sh python -m cloud_rebuild inventory      # stage 1
scripts/node4.sh python -m cloud_rebuild <stage> ...
scripts/node4.sh pytest -q
```

## Inputs

| Input | Where (node4) | Contents |
|---|---|---|
| Snapshot archive | `/mnt/sdc/stalluri/16may25_cfa_archive/<provider>/<year>/<year><month>.zip` | Hourly snapshots, Nov 2017 - Apr 2025. Month zip -> day zip -> `<YYYYMMDDTHHMMSS>/<file>` |
| One-off pulls | `/home/stalluri/CUA/new_cua_parsing_scripts/` | Azure status-history API (Nov 2024, May 2025), AWS Health Dashboard history (2023-2025), GCP incidents (2024) |

## Stages

1. **inventory** (`inventory.py`): reads every snapshot once, stores each distinct
   document under `$CUA_WORK/docs` and writes `$CUA_WORK/manifest.parquet`
   (provider, snapshot, file, sha1). `inventory.versions(provider, file)` gives each
   distinct version with its first/last snapshot time. Parse distinct versions only.
2. **sources**: one module per source turns documents into incidents in the common
   schema (`schema.py`).
3. **checks**: schema validation, invariants, known incidents with official times,
   comparison with the published files.

## Sources and output files

Sources that are not comparable go to separate files. All files share the schema.

| `source` | Provider | Input | Notes |
|---|---|---|---|
| `aws_status_feed` | AWS | snapshot `json-feed.html` | Old Service Health Dashboard, 2017 - 2022 |
| `aws_health_dashboard` | AWS | AWS pulls | New dashboard, 2022 - 2025 |
| `azure_status_history` | Azure | snapshot `history.html` | All incidents posted on the public history page |
| `azure_pir_history` | Azure | Azure API pulls | Mainly incidents with a post-incident review |
| `azure_dashboard` | Azure | snapshot `status-dashboard.html` | Reconstructed from status icons, hourly precision |
| `gcp_status_feed` | GCP | snapshot `json-feed.html` (+ GCP pull for locations) | |

## Schema rules

- All times are UTC.
- `time_source` says how start/end were derived, e.g. `feed` (timestamps in the
  provider feed), `text` (parsed from the incident text), `notification` (first/last
  update time used because the text had none), `snapshot` (first/last snapshot that
  showed the incident). `time_flags` lists anything suspicious.
- `regions` holds canonical provider region codes (`us-east-1`, `eastus`, `us-central1`),
  `;`-separated. Empty means the region is not specified.
- `scope` is `regional`, `multi_region` or `global` only when the source says so
  explicitly (or lists several regions); otherwise `unspecified`.
- `location_source` says where the region came from.
