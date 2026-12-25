"""Verify the comparison and export timings. Run in the directory with measurements."""

import csv
import json
from pathlib import Path
from statistics import median


def load(name):
    return [json.loads(row) for row in Path(name + ".jsonl").read_text().splitlines()]


rows = load("all-perf")
hot = load("hot")
cold = load("cold")
engines = ["rc2", "pandas", "duckdb", "cpp"]
assert len(rows) == 48
cases = []
for count, profile in [
    (12000, "alert"),
    (12000, "quiet"),
    (36000, "quiet"),
    (60000, "dense"),
]:
    group = [r for r in rows if (r["events"], r["profile"]) == (count, profile)]
    assert len({r["sha256"] for r in group}) == 1
    (warm,) = [r for r in hot if (r["events"], r["profile"]) == (count, profile)]
    result = dict(
        n=count,
        users=count // (120 if profile == "dense" else 6),
        alerts=group[0]["alerts"],
        critical=group[0]["critical"],
    )
    for k in engines:
        runs = [r for r in group if r["engine"] == k]
        assert sorted(r["rep"] for r in runs) == [1, 2, 3]
        result[k] = {
            metric: round(median(r[metric] for r in runs), 6)
            for metric in ("total", "signals", "ingest", "rss_mib", "replay")
        }
        result[k]["range"] = [
            round(fn(r["total"] for r in runs), 4) for fn in (min, max)
        ]
        if k != "rc2":
            assert len(warm["samples"][k]) == 9
            result[k]["hot"] = round(median(warm["samples"][k]), 6)
    cases.append(result)
    print(count, profile, round(result["rc2"]["total"] / result["pandas"]["total"], 2))
assert len(cold) == 9 and all(r["sha256"] == rows[0]["sha256"] for r in cold)
for engine in ("rc2", "pandas", "lazy"):
    samples = [r["total"] for r in cold if r["engine"] == engine]
    assert len(samples) == 3
    print(engine, round(median(samples), 4))
with open("resultados.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
Path("cases.json").write_text(json.dumps(cases))
