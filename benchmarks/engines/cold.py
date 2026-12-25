"""CLI latency with the same interpreter and explicit source trees for both patches."""

import os
import sys
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter as clock
from measure import generate

os.umask(0o077)
baseline, windows, lazy = [str(Path(p).resolve()) for p in sys.argv[1:]]
env = dict(
    OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", PATH=os.defpath
)
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    generate(root / "sample.jsonl", 12000, "alert")
    expected = None
    for i in range(3):
        targets = [("rc2", baseline), ("pandas", windows), ("lazy", lazy)]
        for label, src in targets[i:] + targets[:i]:
            args = [
                sys.executable,
                "-c",
                "from aegislake.cli import main; main()",
                "detect",
                "--demo",
                "--input",
                str(root / "sample.jsonl"),
                "--output",
                str(root / f"{label}-{i}"),
            ]
            start = clock()
            output = subprocess.check_output(
                args, cwd=root, env={**env, "PYTHONPATH": src}
            )
            elapsed = clock() - start
            data = json.loads(output)
            assert (
                data["alerts"] == 2000
                and data["critical"] == 1000
                and data["delivery"] == {"mode": "offline"}
            )
            directory = Path(data["directory"])
            digest = hashlib.sha256()
            for p in sorted(p for p in directory.rglob("*") if p.is_file()):
                digest.update(p.relative_to(directory).as_posix().encode())
                digest.update(hashlib.sha256(p.read_bytes()).digest())
            expected = expected or digest.hexdigest()
            assert expected == digest.hexdigest()
            print(
                json.dumps(
                    dict(engine=label, rep=i + 1, total=elapsed, sha256=expected)
                ),
                flush=True,
            )
