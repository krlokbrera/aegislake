"""Synthetic dashboard HTTP latency for catalogs of increasing size."""

import json
import os
import shutil
import tempfile
import threading
from http.client import HTTPConnection
from pathlib import Path
from time import perf_counter as clock
from aegislake import operations as ops
from aegislake.dashboard_server import create_server
from measure import generate
from variants import detector


def get(server, path):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=30)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        assert resp.status == 200
        return json.loads(resp.read())
    finally:
        conn.close()


os.umask(0o077)
ops.signals = detector("pandas")
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    generate(root / "sample.jsonl", 12000, "alert")
    out = root / "out"
    source = ops.detect(root / "sample.jsonl", out, demo=True)
    server = create_server(out, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        previous = 1
        for n in (1, 10, 30):
            for i in range(previous, n):
                shutil.copytree(source, out / f"copy-{i}", copy_function=os.link)
            previous = n
            for i in range(4):
                t0 = clock()
                runs = get(server, "/api/runs")["runs"]
                t1 = clock()
                assert len(runs) == n
                detail = get(server, f"/api/runs/{runs[0]['key']}/dashboard")
                t2 = clock()
                assert len(detail["alerts"]) == 2000
                if i:
                    print(
                        json.dumps(
                            dict(
                                entries=n, rep=i, list_seconds=t1 - t0, detail_seconds=t2 - t1, total=t2 - t0
                            )
                        ),
                        flush=True,
                    )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
