#!/usr/bin/env bash
# Copy the release files of the last run into the repository's traces/ folder.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
traces="$here/../../traces"
for f in cloud_incidents.parquet cloud_impacts.parquet cloud_README.md; do
  cp "$here/output/release/$f" "$traces/$f"
done
echo "published to $traces"
