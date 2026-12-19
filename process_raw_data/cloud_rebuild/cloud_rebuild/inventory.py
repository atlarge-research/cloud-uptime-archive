"""Stage 1: inventory the raw snapshot archive.

The archive holds a snapshot of each provider's status page roughly every hour, but
most snapshots are byte-identical to the previous one. This stage reads every
snapshot once, stores each distinct document a single time (gzip, content-addressed
by SHA-1) and writes a manifest of which snapshot saw which document.

Later stages parse the distinct documents only, and use the manifest to know when
each document version was first and last seen.
"""

import gzip
import hashlib
import io
import os
import re
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed

import pandas as pd

from . import config

SNAPSHOT_RE = re.compile(r"^(\d{8}T\d{6})$")


def doc_path(provider: str, sha: str, name: str):
    return config.DOCS / provider / sha[:2] / f"{sha}.{name}.gz"


def read_doc(provider: str, sha: str, name: str) -> bytes:
    with gzip.open(doc_path(provider, sha, name), "rb") as f:
        return f.read()


def _store(provider: str, sha: str, name: str, data: bytes) -> None:
    path = doc_path(provider, sha, name)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    with gzip.open(tmp, "wb", compresslevel=6) as f:
        f.write(data)
    os.replace(tmp, path)


def scan_month(provider: str, month_zip: str) -> list[dict]:
    """Read one month zip and return one manifest row per (snapshot, file)."""
    _, wanted = config.PROVIDER_FILES[provider]
    rows = []
    seen: set[tuple[str, str]] = set()
    with zipfile.ZipFile(month_zip) as mz:
        for day_name in sorted(n for n in mz.namelist() if n.endswith(".zip")):
            with zipfile.ZipFile(io.BytesIO(mz.read(day_name))) as dz:
                for entry in dz.namelist():
                    parts = entry.strip("/").split("/")
                    if len(parts) != 2 or parts[1] not in wanted:
                        continue
                    snap, name = parts
                    if not SNAPSHOT_RE.match(snap):
                        continue
                    data = dz.read(entry)
                    sha = hashlib.sha1(data).hexdigest()
                    if (sha, name) not in seen:
                        _store(provider, sha, name, data)
                        seen.add((sha, name))
                    rows.append(
                        {
                            "provider": provider,
                            "snapshot": snap,
                            "file": name,
                            "sha1": sha,
                            "size": len(data),
                            "month_zip": os.path.relpath(month_zip, config.ARCHIVE),
                        }
                    )
    return rows


def month_zips():
    for provider, (dirname, _) in config.PROVIDER_FILES.items():
        for year in range(config.FIRST_YEAR, config.LAST_YEAR + 1):
            ydir = config.ARCHIVE / dirname / str(year)
            if not ydir.is_dir():
                continue
            for z in sorted(ydir.glob("*.zip")):
                yield provider, str(z)


def run() -> pd.DataFrame:
    jobs = list(month_zips())
    rows: list[dict] = []
    with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
        futures = {pool.submit(scan_month, p, z): (p, z) for p, z in jobs}
        for i, fut in enumerate(as_completed(futures), 1):
            rows.extend(fut.result())
            if i % 20 == 0 or i == len(jobs):
                print(f"inventory: {i}/{len(jobs)} month zips", flush=True)
    df = pd.DataFrame(rows)
    # Snapshot folder names are UTC (checked with scripts/snapshot_timezone.py).
    df["snapshot_time"] = pd.to_datetime(df["snapshot"], format="%Y%m%dT%H%M%S", utc=True)
    df = df.sort_values(["provider", "file", "snapshot"]).reset_index(drop=True)
    config.WORK.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.MANIFEST, index=False)
    summary = df.groupby(["provider", "file"]).agg(
        snapshots=("sha1", "size"), distinct=("sha1", "nunique"),
        first=("snapshot_time", "min"), last=("snapshot_time", "max"),
    )
    print(summary.to_string())
    return df


def versions(provider: str, name: str) -> pd.DataFrame:
    """Distinct document versions with first/last snapshot time and number of snapshots."""
    m = pd.read_parquet(config.MANIFEST, filters=[("provider", "=", provider), ("file", "=", name)])
    return (
        m.groupby("sha1")
        .agg(first_seen=("snapshot_time", "min"), last_seen=("snapshot_time", "max"), n_snapshots=("snapshot", "size"))
        .reset_index()
        .sort_values("first_seen")
        .reset_index(drop=True)
    )
