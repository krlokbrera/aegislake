"""Pass paths to the two installed CLI binaries in baseline, candidate order."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter as clock
from measure import generate

os.umask(0o077)
env = dict(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", PATH=os.defpath)
baseline, candidate = sys.argv[1:]
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    generate(root / "sample.jsonl", 12000, "alert")
    for i in range(3):
        targets = [("rc2", baseline), ("pandas", candidate)]
        for label, exe in targets if i % 2 == 0 else targets[::-1]:
            cmd = [
                exe,
                "detect",
                "--demo",
                "--input",
                str(root / "sample.jsonl"),
                "--output",
                str(root / f"{label}-{i}"),
            ]
            start = clock()
            output = subprocess.check_output(cmd, env=env)
            elapsed = clock() - start
            data = json.loads(output)
            assert (
                data["alerts"] == 2000
                and data["critical"] == 1000
                and data["delivery"] == {"mode": "offline"}
            )
            print(json.dumps(dict(engine=label, rep=i + 1, total=elapsed)), flush=True)
