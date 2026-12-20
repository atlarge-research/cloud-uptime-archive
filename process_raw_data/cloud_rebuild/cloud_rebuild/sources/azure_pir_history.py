"""azure_pir_history: Azure status history pulled once from the history API (Nov 2024 and May 2025).

Inputs (config.PULLS):
- azure_descriptions.parquet (Nov 2024 pull) and upto_may_2025/azure_provider.parquet (May 2025 pull):
  one ``description`` column with the raw HTML of one post per row;
- the raw result pages of both pulls: "azure history data/azure_hist_*.html" (Nov 2024) and
  "azure history 2025/azure_hist_*.html" (May 2025). These carry the post dates (the parquet rows of
  the old layout do not).

All posts are parsed with azure_common.parse_history_html and deduplicated by tracking ID; the May 2025
pull wins over Nov 2024 (later text), and raw pages win over parquet rows of the same pull (they have
the post date). The pulls are the "post-incident review" archive (Nov 2019 - Apr 2025), i.e. mostly
larger incidents, so they are kept apart from azure_status_history.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from .. import config, schema
from . import azure_common as ac

SOURCE = "azure_pir_history"

PULLS = [
    # (pull name, parquet, raw page dir); later pulls first = higher priority
    ("2025-05", "upto_may_2025/azure_provider.parquet", "azure history 2025"),
    ("2024-11", "azure_descriptions.parquet", "azure history data"),
]


def _page_no(p: Path) -> int:
    m = re.search(r"(\d+)", p.stem)
    return int(m.group(1)) if m else 0


_BLOCK_RE = re.compile(r'class="(?:column small-11|col-sm-11 incident-history-item)"')


def load_posts(pulls_dir: Path = None, require: bool = True) -> pd.DataFrame:
    """One row per (pull, input, post) with the parsed fields.

    Checks that every input is present (``require``) and that every post block of every input is
    read: raw pages must give as many posts as they have post blocks, parquet rows exactly one each.
    """
    base = Path(pulls_dir or config.PULLS)
    rows, problems = [], []
    for prio, (pull, pq, raw) in enumerate(PULLS):
        rdir = base / raw
        pages = sorted(rdir.glob("azure_hist_*.html"), key=_page_no)
        if require and not pages:
            problems.append(f"no raw pages in {rdir}")
        for page in pages:
            html = page.read_text(encoding="utf-8", errors="replace")
            items = ac.parse_history_html(html)
            expected = len(_BLOCK_RE.findall(html))
            if len(items) != expected:
                problems.append(f"{page}: {expected} post blocks, {len(items)} read")
            for pos, it in enumerate(items):
                rows.append({"pull": pull, "prio": prio * 2, "input": f"{raw}/{page.name}", "pos": pos, "item": it})
        pqp = base / pq
        if not pqp.exists():
            if require:
                problems.append(f"missing {pqp}")
            continue
        for pos, html in enumerate(pd.read_parquet(pqp)["description"]):
            items = ac.parse_history_html(html)
            if len(items) != 1:
                problems.append(f"{pq} row {pos}: {len(items)} posts")
            for it in items:
                rows.append({"pull": pull, "prio": prio * 2 + 1, "input": pq, "pos": pos, "item": it})
    if problems:
        raise ValueError("azure_pir_history inputs: " + "; ".join(problems))
    df = pd.DataFrame(rows)
    for f in ("post_date", "title", "tracking_id", "text", "layout", "date_flags"):
        df[f] = [getattr(i, f) for i in df["item"]]
    return df.drop(columns="item")


def dedup(posts: pd.DataFrame) -> pd.DataFrame:
    """One row per incident: tracking ID, else post date + normalised title. Highest-priority input
    wins; a missing post date is filled from any other copy."""
    p = posts.copy()
    p["key"] = [tid if tid else f"{d}:{ac.title_key(t)}" for tid, d, t in zip(p.tracking_id, p.post_date, p.title)]
    # rows without tracking ID and without date cannot be keyed reliably by date; key by title
    nodate = (p.tracking_id == "") & p.post_date.isna()
    p.loc[nodate, "key"] = "nodate:" + p.loc[nodate, "title"].map(ac.title_key)
    p = p.sort_values(["key", "prio", "pos"])
    dates = p.dropna(subset=["post_date"]).groupby("key")["post_date"].first()
    pulls = p.groupby("key")["pull"].agg(lambda s: ";".join(sorted(set(s))))
    best = p.drop_duplicates("key").set_index("key")
    best["post_date"] = best["post_date"].fillna(dates.reindex(best.index))
    best["pulls"] = pulls
    return best.reset_index()


def build_rows(best: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in best.itertuples():
        summary = ac.impact_summary(r.text)
        tf = ac.time_fields(r.text, r.post_date if pd.notna(r.post_date) else None)
        lf = ac.location_fields(r.title, summary, (), r.text, tf["start_time"] is not None)
        flags = [f for f in tf["time_flags"].split(";") if f] + lf.pop("location_flags") + list(r.date_flags)
        if ac.is_pointer_notice(r.text, tf["start_time"] is not None):
            flags.append("superseded_notice")
            lf["scope"] = "unspecified"
        if pd.isna(r.post_date):
            flags.append("no_post_date")
        prec = ac.text_precision(tf["start_time"], tf["end_time"])
        has_review, review_url, rflags = ac.review_info(r.title, r.text, r.tracking_id)
        flags += rflags
        rows.append({
            "provider": "azure",
            "source": SOURCE,
            "incident_id": f"azure:{r.key}",
            "title": r.title,
            "description": r.text,
            "has_review": has_review,
            "review_url": review_url,
            "severity": "",  # posts have no level; azure_incidents takes it from a matched dashboard outage
            "start_precision_min": prec[0],
            "end_precision_min": prec[1],
            "start_time": tf["start_time"],
            "end_time": tf["end_time"],
            "time_source": tf["time_source"],
            "time_flags": ";".join(dict.fromkeys(flags)),
            **lf,
            "_post_date": r.post_date,
            "_tracking_id": r.tracking_id,
            "_pulls": r.pulls,
        })
    return pd.DataFrame(rows)


def compare_with_history(pir: pd.DataFrame) -> str:
    """How many azure_status_history incidents (in the overlap periods) are in the PIR list."""
    hp = config.OUTPUT / "azure_status_history.parquet"
    if not hp.exists():
        return "azure_status_history.parquet not found"
    h = pd.read_parquet(hp)
    hx = config.WORK / "azure_status_history.extra.parquet"
    if hx.exists():
        h = h.merge(pd.read_parquet(hx), on="incident_id", how="left")
    pir_start = pir["start_time"].min()
    lines = []
    pir_tids = set(pir["_tracking_id"]) - {""}
    t = h["start_time"].fillna(h["first_seen"])
    for name, lo, hi in [("Nov 2019 - Apr 2020", "2019-11-01", "2020-05-01"),
                         ("Jul 2024 - Apr 2025", "2024-07-01", "2025-05-01")]:
        hh = h[(t >= pd.Timestamp(lo, tz="UTC")) & (t < pd.Timestamp(hi, tz="UTC"))]
        pt = pir["start_time"]
        pp = pir[(pt >= pd.Timestamp(lo, tz="UTC")) & (pt < pd.Timestamp(hi, tz="UTC"))]
        by_tid = hh["_tracking_id"].isin(pir_tids)
        # time fallback only where the history post has no tracking ID (never across two different IDs)
        by_time = (hh["_tracking_id"] == "") & hh["start_time"].isin(set(pp["start_time"].dropna()))
        matched = (by_tid | by_time)
        hist_tids = set(hh["_tracking_id"]) - {""}
        notid_starts = set(hh.loc[hh["_tracking_id"] == "", "start_time"].dropna())
        p_in_h = pp["_tracking_id"].isin(hist_tids) | pp["start_time"].isin(notid_starts)
        lines.append(f"- {name}: {len(hh)} history incidents, {int(matched.sum())} of them in the PIR list; "
                     f"{len(pp)} PIR incidents, {int(p_in_h.sum())} of them in the history snapshots")
    lines.append(f"- PIR list starts at {pir_start}")
    return "\n".join(lines)


def run() -> pd.DataFrame:
    posts = load_posts()
    best = dedup(posts)
    df = build_rows(best)
    extra = df[[c for c in df.columns if c.startswith("_")]]
    out = schema.conform(df)
    problems = schema.validate(out)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp = schema.conform(ac.post_impacts(out), schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, out)
    assert problems == [], problems
    imp.to_parquet(config.OUTPUT / f"{SOURCE}_impacts.parquet", index=False)
    pd.concat([out[["incident_id"]], extra], axis=1).to_parquet(config.WORK / f"{SOURCE}.extra.parquet", index=False)
    print(f"{SOURCE}: {len(posts)} posts read from {posts['input'].nunique()} inputs (all post blocks read), "
          f"{len(out)} incidents")
    print("by pull:", best["pulls"].value_counts().to_dict())
    print("without tracking id:", int((best["tracking_id"] == "").sum()), "without post date:",
          int(best["post_date"].isna().sum()))
    t = out["start_time"]
    print(out.groupby(t.dt.year).size().to_string())
    print("no start:", int(t.isna().sum()))
    print("time_source:", out["time_source"].value_counts().to_dict())
    print("location_source:", out["location_source"].value_counts().to_dict())
    print("scope:", out["scope"].value_counts().to_dict())
    print(compare_with_history(pd.concat([out, extra], axis=1)))
    return out
