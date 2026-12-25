"""Linux only. Measure the installed detector on isolated, synthetic, closed batches."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import resource
import tempfile
from time import perf_counter
from unittest.mock import patch

from aegislake import __version__, operations as ops
from aegislake.dashboard_server import catalog
from aegislake.lake import file_sha256
from engines.measure import generate
from scenarios import CASES


def initialize(barrier):
    global ready
    ready = barrier


def worker(index, profile, count):
    phases = {}

    def timed(fn):
        def measure(*args, **kwargs):
            start = perf_counter()
            result = fn(*args, **kwargs)
            phases[fn.__name__] = perf_counter() - start
            return result

        return measure

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        path, out = root / "events.jsonl", root / "out"
        generate(path, count, profile, prefix=f"{index}-" if index else "")
        with (
            patch.object(ops, "signals", timed(ops.signals)),
            patch.object(ops, "ingest", timed(ops.ingest)),
            patch.object(ops, "finish_batch", timed(ops.finish_batch)),
        ):
            ready.wait(timeout=180)
            start = perf_counter()
            directory = ops.detect(path, out, demo=True)
            end = perf_counter()
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
            ready.wait(timeout=180)  # Keep verification and teardown out of other workers' timings.
        before = perf_counter()
        reused = ops.detect(path, out, demo=True)
        replay = perf_counter() - before
        data, marker = ops.verify_batch(directory)
        users = count // (120 if profile == "dense" else 6)
        alerts = (users + 19) // 20 if profile == "quiet" else users
        critical = alerts if profile == "quiet" else (users + 1) // 2
        if (
            reused != directory
            or len(catalog(out)) != 1
            or marker["alerts"] != alerts
            or marker["quality"] != dict(input_lines=count, accepted=count, rejected=0, duplicates=0)
            or sum(a["severity"] == "critical" for a in data["alerts"]) != critical
            or marker["input_sha256"] != file_sha256(path)
        ):
            raise ValueError("unexpected batch or replay")
        return dict(
            start=start,
            end=end,
            rss_mib=rss,
            alerts=alerts,
            critical=critical,
            digest=marker["alerts_sha256"],
            replay=replay,
            output_bytes=sum(p.stat().st_size for p in directory.rglob("*") if p.is_file()),
            dashboard_bytes=(directory / "dashboard.json").stat().st_size,
            **phases,
        )


def trial(profile, count, workers):
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(
        workers, mp_context=ctx, initializer=initialize, initargs=(ctx.Barrier(workers),)
    ) as pool:
        jobs = [pool.submit(worker, i, profile, count) for i in range(workers)]
        rows = [job.result() for job in jobs]
    span = max(r["end"] for r in rows) - min(r["start"] for r in rows)
    for row in rows:
        row["seconds"] = row.pop("end") - row.pop("start")
    return dict(
        profile=profile,
        events=count,
        workers=workers,
        wall_s=span,
        events_per_s=count * workers / span,
        batches=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Linux":
        parser.error("ru_maxrss units require Linux")
    os.umask(0o077)
    os.environ.update(OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="1")
    cases = (("alert", 120, 1), ("quiet", 120, 2), ("dense", 120, 1)) if args.smoke else CASES
    expected = {}
    for rep in range(1 if args.smoke else 3):
        for case in cases[rep:] + cases[:rep]:
            row = trial(*case)
            for i, batch in enumerate(row["batches"]):
                key = (*case[:2], i)
                if expected.setdefault(key, batch["digest"]) != batch["digest"]:
                    raise ValueError("alert output changed across runs")
            print(json.dumps(dict(version=__version__, rep=rep + 1, **row)), flush=True)


if __name__ == "__main__":
    main()
