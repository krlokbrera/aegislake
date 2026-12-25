"""Validate the full scale series and produce a compact CSV using only the standard library."""

import csv
import json
from pathlib import Path
from statistics import median
import sys

from scenarios import CASES


def summarize(rows):
    groups = {}
    digests = {}
    for row in rows:
        workers = row["workers"]
        key = row["profile"], row["events"], workers
        if len(row["batches"]) != workers or workers < 1:
            raise ValueError(f"invalid worker count for {key}")
        for i, batch in enumerate(row["batches"]):
            if digests.setdefault((*key[:2], i), batch["digest"]) != batch["digest"]:
                raise ValueError(f"inconsistent output for {key}")
        groups.setdefault(key, []).append(row)
    if len({r["version"] for r in rows}) != 1:
        raise ValueError("use a single release")
    if set(groups) != set(CASES):
        raise ValueError("unexpected or incomplete scenario matrix")
    for key in CASES:
        group = groups[key]
        if sorted(r["rep"] for r in group) != [1, 2, 3]:
            raise ValueError(f"missing or repeated measurements for {key}")
        profile, events, workers = key
        wall = [r["wall_s"] for r in group]
        batches = [b for r in group for b in r["batches"]]
        yield dict(
            profile=profile,
            events=events,
            workers=workers,
            alerts=batches[0]["alerts"],
            seconds=round(median(wall), 4),
            min_s=round(min(wall), 4),
            max_s=round(max(wall), 4),
            events_s=round(events * workers / median(wall)),
            **{
                k: round(median(b[k] for b in batches), 5)
                for k in (
                    "rss_mib",
                    "output_bytes",
                    "dashboard_bytes",
                    "ingest",
                    "signals",
                    "finish_batch",
                    "replay",
                )
            },
            peak_worker_mib=round(max(b["rss_mib"] for b in batches), 2),
        )


if __name__ == "__main__":
    results = list(summarize([json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]))
    writer = csv.DictWriter(sys.stdout, fieldnames=list(results[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(results)
