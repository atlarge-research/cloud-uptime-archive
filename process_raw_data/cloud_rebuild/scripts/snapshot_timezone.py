"""Find the time zone of snapshot folder names (YYYYMMDDTHHMMSS).

Each AWS feed entry has a UTC epoch `date`. The first snapshot that contains an entry
must have been taken after that date, so (first snapshot name - date) shows the offset
between the folder-name clock and UTC: values in [0, 1 h) mean the names are UTC,
values in [1 h, 2 h) mean UTC+1, and so on. Split by summer/winter to detect DST.
"""

import json

import pandas as pd

from cloud_rebuild import inventory

vers = inventory.versions("aws", "json-feed.html")
first_seen: dict[tuple, pd.Timestamp] = {}
for row in vers.itertuples():
    feed = json.loads(inventory.read_doc("aws", row.sha1, "json-feed.html"))
    for e in feed.get("archive", []) + feed.get("current", []):
        key = (e["service"], e["date"])
        if key not in first_seen or row.first_seen < first_seen[key]:
            first_seen[key] = row.first_seen

df = pd.DataFrame([(k[1], v) for k, v in first_seen.items()], columns=["date", "first_snapshot"])
df["posted_utc"] = pd.to_datetime(df["date"].astype(int), unit="s")
df = df[df["posted_utc"] > vers["first_seen"].min()]  # entries posted after the archive started
df["delay_h"] = (df["first_snapshot"] - df["posted_utc"]).dt.total_seconds() / 3600
df["season"] = df["posted_utc"].dt.month.map(lambda m: "summer (Apr-Oct)" if 4 <= m <= 10 else "winter (Nov-Mar)")
df["bucket"] = pd.cut(df["delay_h"], [-48, -1, 0, 1, 2, 3, 6, 48], right=False)
print(df.groupby(["season", "bucket"], observed=True).size().unstack(0).to_string())
print(df.groupby("season")["delay_h"].describe().to_string())
