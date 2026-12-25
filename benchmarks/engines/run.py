"""Launch isolated workers serially. All fixtures and run trees are temporary."""

import os
import subprocess
import sys
import json
from pathlib import Path

base = Path(__file__).resolve().parent
env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
cases = [(12000, "alert"), (12000, "quiet"), (60000, "dense"), (36000, "quiet")]
engines = sys.argv[1:] or ["rc2", "pandas", "duckdb", "cpp"]
for rep in range(3):
    for count, profile in cases:
        for engine in engines[rep % len(engines) :] + engines[: rep % len(engines)]:
            p = subprocess.run(
                [sys.executable, str(base / "measure.py"), engine, str(count), profile],
                env=env,
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            )
            row = json.loads(p.stdout)
            row["rep"] = rep + 1
            print(json.dumps(row), flush=True)
