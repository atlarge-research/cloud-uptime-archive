#!/usr/bin/env bash
# Sync this package to node4 and run a command there inside its uv environment.
#   scripts/node4.sh python -m cloud_rebuild inventory
#   scripts/node4.sh pytest -q
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
remote=/mnt/sdc/stalluri/cua-rebuild-code
rsync -a --delete --exclude .venv --exclude __pycache__ --exclude output --exclude published "$here/" "node4:$remote/"
# The published (old) files, for comparison in the checks stage.
rsync -a "$here"/../../traces/*_fixed_infra_cloud.parquet "node4:$remote/published/"
# output/ is produced on node4; copy it back after the command. Notes (*.notes.md) are edited
# locally, so only output/release/ (fully generated) is mirrored with deletions.
ssh -o BatchMode=yes node4 "cd $remote && PYTHONPATH=$remote nice -n 5 ~/.local/bin/uv run --quiet $*"
rsync -a --exclude release "node4:$remote/output/" "$here/output/" 2>/dev/null || true
rsync -a --delete "node4:$remote/output/release/" "$here/output/release/" 2>/dev/null || true
