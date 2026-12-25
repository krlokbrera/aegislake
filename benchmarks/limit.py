"""Check the real dashboard alert limit without changing application constants."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from aegislake.dashboard import MAX_ALERTS
from aegislake.dashboard_server import catalog
from aegislake.operations import detect
from engines.measure import generate


def main():
    with TemporaryDirectory() as work:
        source, out = Path(work) / "input.jsonl", Path(work) / "out"
        count = (MAX_ALERTS + 1) * 6
        generate(source, count, "alert")
        try:
            detect(source, out, demo=True)
        except ValueError as exc:
            if "alert windows" not in str(exc):
                raise
            reason = str(exc)
        else:
            raise RuntimeError("excess alerts escaped the dashboard limit")
        (pending,) = out.iterdir()
        if not pending.name.endswith(".partial") or (pending / "scoring.json").exists() or catalog(out):
            raise RuntimeError("incomplete batch was published")
        alerts = len(json.loads((pending / "gold/alerts.json").read_text()))
        if alerts != MAX_ALERTS + 1:
            raise RuntimeError("wrong alert count")
        print(json.dumps(dict(events=count, alerts=alerts, rejected=reason, visible_batches=0)))


if __name__ == "__main__":
    main()
