"""Linux synthetic batch benchmark. Run with the unmodified rc2 installed."""

import argparse
import hashlib
import json
from pathlib import Path
import resource
import tempfile
from time import perf_counter as clock
import os

from aegislake import operations as ops
from aegislake.dashboard_server import catalog


def generate(path, count, profile, prefix=""):
    # All rows are synthetic. One 15-minute window. Same pattern as the release load test.
    width = {"alert": 6, "quiet": 6, "dense": 120}[profile]
    if count <= 0 or count % width:
        raise ValueError("use complete identities")
    with path.open("w") as f:
        for i in range(count // width):
            for j in range(width):
                quiet = profile == "quiet" and i % 20 != 0
                event = dict(
                    event_id=f"sample-{prefix}{i}-{j}",
                    timestamp=f"2026-03-02T03:{j % 15:02d}:{j // 15:02d}Z",
                    user=f"identity-{prefix}{i}",
                    source="source",
                    destination="app",
                    country="unknown",
                    mfa=None,
                    success=quiet or (j % 15 == min(width - 1, 14) and i % 2 == 0),
                )
                f.write(json.dumps(event) + "\n")


def measure(mode, count, profile):
    if mode != "rc2":
        from variants import detector

        ops.signals = detector(mode)
    phases = {}

    def timed(name, fn):
        def track(*a, **kw):
            start = clock()
            output = fn(*a, **kw)
            phases[name] = clock() - start
            return output

        return track

    for name in ["signals", "ingest", "finish_batch"]:
        setattr(ops, name, timed(name, getattr(ops, name)))
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        path = root / "sample.jsonl"
        generate(path, count, profile)
        start = clock()
        directory = ops.detect(path, root / "out", demo=True)
        end = clock()
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        assert ops.detect(path, root / "out", demo=True) == directory
        replay = clock()
        cat = catalog(root / "out")
        after = clock()
        assert len(cat) == 1
        data, meta = ops.verify_batch(directory)
        n = count // (120 if profile == "dense" else 6)
        assert meta["quality"]["accepted"] == count
        assert meta["alerts"] == (n if profile != "quiet" else (n + 19) // 20)
        critical = sum(x["severity"] == "critical" for x in data["alerts"])
        assert critical == ((n + 1) // 2 if profile != "quiet" else meta["alerts"])
        files = sorted(p for p in directory.rglob("*") if p.is_file())
        digest = hashlib.sha256()
        for p in files:
            digest.update(p.relative_to(directory).as_posix().encode())
            digest.update(hashlib.sha256(p.read_bytes()).digest())
        return dict(
            engine=mode,
            profile=profile,
            events=count,
            alerts=meta["alerts"],
            critical=critical,
            total=end - start,
            **phases,
            replay=replay - end,
            catalog=after - replay,
            rss_mib=peak / 1024,
            child_mib=child / 1024,
            sha256=digest.hexdigest(),
            size_bytes=sum(p.stat().st_size for p in files),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("engine", choices=["rc2", "pandas", "duckdb", "cpp"])
    p.add_argument("events", type=int)
    p.add_argument("profile", choices=["quiet", "alert", "dense"])
    args = p.parse_args()
    os.umask(0o077)
    print(json.dumps(measure(args.engine, args.events, args.profile)))
