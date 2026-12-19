"""Paths and constants shared by all stages.

Paths can be overridden with environment variables so the same code runs on node4
(where the raw archive lives) and in tests.
"""

import os
from pathlib import Path

# Raw snapshot archive: <provider>/<year>/<year><month>.zip -> <yyyymmdd>.zip -> <snapshot>/<file>
ARCHIVE = Path(os.environ.get("CUA_ARCHIVE", "/mnt/sdc/stalluri/16may25_cfa_archive"))

# One-off pulls made later (Azure status history API, AWS Health Dashboard, GCP incidents).
PULLS = Path(os.environ.get("CUA_PULLS", "/home/stalluri/CUA/new_cua_parsing_scripts"))

# Scratch space for the content-addressed document cache and intermediate tables.
WORK = Path(os.environ.get("CUA_WORK", "/mnt/sdc/stalluri/cua-rebuild-work"))

# Final outputs (small, committed to git).
OUTPUT = Path(os.environ.get("CUA_OUTPUT", Path(__file__).resolve().parent.parent / "output"))

DOCS = WORK / "docs"
MANIFEST = WORK / "manifest.parquet"

# Which files in each snapshot carry incident data.
PROVIDER_FILES = {
    "aws": ("cloud-amazon-web-services", ["json-feed.html"]),
    "azure": ("cloud-microsoft-azure", ["history.html", "status-dashboard.html"]),
    "gcp": ("cloud-google-cloud-platform", ["json-feed.html"]),
}

FIRST_YEAR = 2017
LAST_YEAR = 2025

WORKERS = int(os.environ.get("CUA_WORKERS", "20"))
