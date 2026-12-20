"""Stage 3: checks over all source outputs.

Writes output/checks_report.md with:
- schema problems per source,
- coverage per source and year (and months without any incident),
- time and location quality per source and year,
- agreement with tests/known_incidents.csv (official times),
- comparison with the published *_fixed_infra_cloud.parquet files (2018-2020).
"""

from pathlib import Path

import pandas as pd

from . import config, schema

ROOT = Path(__file__).resolve().parent.parent
KNOWN = ROOT / "tests" / "known_incidents.csv"
PUBLISHED = ROOT / "published" if (ROOT / "published").is_dir() else ROOT.parent.parent / "traces"
MATCH_WINDOW = pd.Timedelta(hours=6)


def load_sources() -> dict[str, pd.DataFrame]:
    out = {}
    for p in sorted(config.OUTPUT.glob("*.parquet")):
        df = pd.read_parquet(p)
        if "source" in df and "incident_id" in df:
            out[p.stem] = df
    return out


def md(df: pd.DataFrame) -> str:
    return df.to_markdown() if len(df) else "_none_"


def coverage(sources: dict[str, pd.DataFrame]) -> str:
    rows = []
    for name, df in sources.items():
        t = df["start_time"].fillna(df["first_seen"])
        rows.append(t.dt.year.dropna().astype(int).value_counts().rename(name))
    table = pd.concat(rows, axis=1).fillna(0).astype(int).sort_index().T
    gaps = []
    for name, df in sources.items():
        t = df["start_time"].fillna(df["first_seen"]).dropna()
        if t.empty:
            continue
        t = t.dt.tz_localize(None)
        months = pd.period_range(t.min().to_period("M"), t.max().to_period("M"), freq="M")
        present = set(t.dt.to_period("M"))
        missing = [str(m) for m in months if m not in present]
        gaps.append(f"- `{name}`: {len(missing)} months without incidents" + (f": {', '.join(missing[:40])}" if missing else ""))
    return "### Incidents per year\n\n" + md(table) + "\n\n### Months without incidents\n\n" + "\n".join(gaps)


def quality(sources: dict[str, pd.DataFrame]) -> str:
    parts = []
    for name, df in sources.items():
        year = df["start_time"].fillna(df["first_seen"]).dt.year.rename("year")
        dur_h = (df["end_time"] - df["start_time"]).dt.total_seconds() / 3600
        q = pd.DataFrame({
            "incidents": df.groupby(year).size(),
            "no_start": df["start_time"].isna().groupby(year).sum(),
            "no_end": df["end_time"].isna().groupby(year).sum(),
            "flagged": (df["time_flags"] != "").groupby(year).sum(),
            "dur_median_h": dur_h.groupby(year).median().round(2),
            "dur_gt_7d": (dur_h > 24 * 7).groupby(year).sum(),
            "with_region": (df["regions"] != "").groupby(year).sum(),
        })
        ts = df["time_source"].value_counts().to_dict()
        ls = df["location_source"].value_counts().to_dict()
        sc = df["scope"].value_counts().to_dict()
        flags = df["time_flags"].str.split(";").explode()
        flags = flags[flags != ""].value_counts().head(10).to_dict()
        parts.append(f"#### `{name}`\n\n{md(q)}\n\n- time_source: {ts}\n- location_source: {ls}\n- scope: {sc}\n- top time_flags: {flags}\n")
    return "\n".join(parts)


def known_incidents(sources: dict[str, pd.DataFrame]) -> str:
    if not KNOWN.exists():
        return "_tests/known_incidents.csv not found_"
    known = pd.read_csv(KNOWN)
    known["start_utc"] = pd.to_datetime(known["start_utc"], utc=True)
    known["end_utc"] = pd.to_datetime(known["end_utc"], utc=True)
    rows = []
    for k in known.itertuples():
        kregions = set(str(k.regions).split(";")) - {"", "nan"}
        for name, df in sources.items():
            if df["provider"].iloc[0] != k.provider:
                continue
            start = df["start_time"].fillna(df["first_seen"])
            end = df["end_time"].fillna(df["last_seen"])
            cand = df[(start <= k.end_utc + MATCH_WINDOW) & (end >= k.start_utc - MATCH_WINDOW)]
            if kregions:
                cand = cand[cand["regions"].map(lambda r: bool(kregions & set(r.split(";"))) or r == "")]
            if cand.empty:
                rows.append({"incident": k.name, "source": name, "match": "none"})
                continue
            # Closest on start and end together; on ties prefer a service named in the known incident.
            words = {w.lower() for w in str(k.name).replace("/", " ").split() if len(w) > 2}
            named = cand["service_name"].str.lower().map(lambda s: any(w in s for w in words))
            d = (start[cand.index] - k.start_utc).abs() + (end[cand.index] - k.end_utc).abs()
            best = cand.assign(d=d, named=~named).sort_values(["d", "named"]).iloc[0]
            rows.append({
                "incident": k.name, "source": name, "match": best["incident_id"][:40],
                "start_diff_min": round((best["start_time"] - k.start_utc).total_seconds() / 60) if pd.notna(best["start_time"]) else None,
                "end_diff_min": round((best["end_time"] - k.end_utc).total_seconds() / 60) if pd.notna(best["end_time"]) else None,
                "regions": best["regions"], "known_regions": ";".join(sorted(kregions)),
            })
    return md(pd.DataFrame(rows))


def published_comparison(sources: dict[str, pd.DataFrame]) -> str:
    vendor = {"aws": "AWS", "azure": "Azure", "gcp": "GCP"}
    rows = []
    for year in (2018, 2019, 2020):
        p = PUBLISHED / f"{year}_fixed_infra_cloud.parquet"
        if not p.exists():
            continue
        old = pd.read_parquet(p)
        for prov, v in vendor.items():
            row = {"year": year, "provider": prov, "published": int((old["vendor"] == v).sum())}
            for name, df in sources.items():
                if df["provider"].iloc[0] == prov:
                    t = df["start_time"].fillna(df["first_seen"])
                    row[name] = int((t.dt.year == year).sum())
            rows.append(row)
    return md(pd.DataFrame(rows).fillna(0))


def run() -> None:
    sources = load_sources()
    problems = {n: schema.validate(df) for n, df in sources.items()}
    report = [
        "# Checks report\n",
        "## Schema\n\n" + "\n".join(f"- `{n}`: {'ok' if not p else '; '.join(p)}" for n, p in problems.items()),
        "## Coverage\n\n" + coverage(sources),
        "## Time and location quality\n\n" + quality(sources),
        "## Known incidents (official times)\n\n" + known_incidents(sources),
        "## Published files vs rebuild (incidents per year)\n\n" + published_comparison(sources),
    ]
    out = config.OUTPUT / "checks_report.md"
    out.write_text("\n\n".join(report) + "\n")
    print(f"wrote {out}")
    for n, p in problems.items():
        print(n, "ok" if not p else p)
