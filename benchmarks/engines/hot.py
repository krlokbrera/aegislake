"""Measure aggregation once dependencies and code have been loaded."""

from statistics import median
import tempfile
from pathlib import Path
from time import perf_counter as clock
import json
from aegislake.lake import ingest
from variants import detector
from measure import generate

for count, profile in [(12000, "alert"), (12000, "quiet"), (60000, "dense"), (36000, "quiet")]:
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        path = root / "sample.jsonl"
        generate(path, count, profile)
        df, _ = ingest(path, root / "lake")
        engines = ["pandas", "duckdb", "cpp"]
        timings = {k: [] for k in engines}
        expected = detector("pandas")(df)
        for i in range(10):
            j = i % 3
            for key in engines[j:] + engines[:j]:
                fn = detector(key)
                t0 = clock()
                output = fn(df)
                elapsed = clock() - t0
                assert output == expected
                if i:
                    timings[key].append(elapsed)
        print(
            json.dumps(
                dict(
                    profile=profile,
                    events=count,
                    median={k: median(t) for k, t in timings.items()},
                    samples=timings,
                )
            ),
            flush=True,
        )
