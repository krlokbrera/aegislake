"""Batch, inbox and dispatch commands for private identity operations."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

from aegislake.contracts import strict_json
from aegislake.delivery import TARGETS, deliver, export_bi
from aegislake.lake import file_sha256, write_json
from aegislake.operations import batch_identity, detect, verify_batch


def register(commands):
    job = commands.add_parser("detect", help="Detect identity signals, export BI and optionally route alerts")
    job.add_argument("--input", type=Path, required=True)
    watch = commands.add_parser("watch", help="Process immutable files atomically placed in a private inbox")
    watch.add_argument("--inbox", type=Path, required=True)
    for parser in (job, watch):
        parser.add_argument(
            "--format", choices=["canonical", "wazuh", "entra", "splunk"], default="canonical"
        )
        parser.add_argument("--output", type=Path, default=Path("runs"))
        parser.add_argument("--min-failures", type=int, default=5)
        parser.add_argument("--demo", action="store_true", help="Mark synthetic inputs and disable delivery")
    watch.add_argument("--interval", type=int, default=60)
    watch.add_argument("--once", action="store_true", help="Process backlog then exit")
    sync = commands.add_parser("dispatch", help="Refresh BI and optionally deliver an existing scored batch")
    sync.add_argument("--run", type=Path, required=True)
    for parser in (job, sync, watch):
        parser.add_argument(
            "--send",
            choices=sorted(TARGETS),
            nargs="+",
            default=[],
            help="Opt in to HTTPS destinations (default: offline)",
        )


def process(args, source=None):
    if source is not None:
        directory = detect(
            source,
            args.output,
            format=args.format,
            minimum=args.min_failures,
            key=os.getenv("AEGIS_PSEUDONYM_KEY", "").encode(),
            demo=args.demo,
        )
    else:
        directory = args.run
    rows = export_bi(directory)
    quality = strict_json((directory / "scoring.json").read_bytes())["quality"]
    counters = {field: int(quality[field]) for field in ("accepted", "duplicates", "input_lines", "rejected")}
    status = deliver(directory, args.send) if args.send else {"mode": "offline"}
    print(
        json.dumps(
            {
                "directory": str(directory.resolve()),
                "quality": counters,
                "alerts": len(rows),
                "critical": sum(r["severity"] == "critical" for r in rows),
                "delivery": status,
            }
        ),
        flush=True,
    )
    return None if status.get("failed") or status.get("invalid_targets") else directory


ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    OverflowError,
    RecursionError,
    sqlite3.Error,
)


def consume(args):
    # Files stay in place until the operator archives them. Never move or delete inputs.
    if (
        args.inbox.is_symlink()
        or args.output.is_symlink()
        or not args.inbox.is_dir()
        or args.output.resolve() == args.inbox.resolve()
    ):
        raise ValueError("use a separate inbox")
    state = args.output / ".processed"
    if state.is_symlink():
        raise ValueError("invalid state path")
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    suffixes = {".json"} if args.format == "entra" else {".ndjson", ".jsonl"}
    ready = sorted(
        p
        for p in args.inbox.iterdir()
        if p.suffix in suffixes and p.is_file() and not p.is_symlink() and not p.name.startswith(".")
    )
    errors = 0
    for path in ready:
        try:
            fingerprint = file_sha256(path)
            expected, _ = batch_identity(
                fingerprint,
                args.format,
                args.min_failures,
                args.demo,
                os.getenv("AEGIS_PSEUDONYM_KEY", "").encode(),
            )
            token = hashlib.sha256(
                json.dumps(
                    [fingerprint, args.format, args.min_failures, args.demo, sorted(set(args.send))]
                ).encode()
            ).hexdigest()
            marker = state / (token + ".json")
            if marker.is_symlink():
                raise ValueError("invalid processing receipt")
            if marker.exists():
                receipt = strict_json(marker.read_bytes())
                if (
                    receipt.get("status") != "complete"
                    or receipt.get("token") != token
                    or receipt.get("batch") != expected
                ):
                    raise ValueError("stale or invalid processing receipt")
                # Do not silently skip a lost or corrupted output, or replay a prior release.
                _, meta = verify_batch(args.output / expected)
                if meta["run_id"] != expected or meta["input_sha256"] != fingerprint:
                    raise ValueError("unexpected batch for receipt")
                continue
            directory = process(args, path)
            if directory and directory.name == expected and file_sha256(path) == fingerprint:
                write_json(marker, {"status": "complete", "batch": expected, "token": token})
                continue
        except ERRORS:
            errors += 1
            continue
        errors += 1
    print(json.dumps({"inbox_files": len(ready), "failed_batches": errors}), flush=True)
    return errors


def execute(args, parser):
    try:
        if args.command in {"detect", "watch"}:
            if args.demo and args.send:
                parser.error("demo batches cannot send alerts")
            if args.format != "canonical" and len(os.getenv("AEGIS_PSEUDONYM_KEY", "").encode()) < 32:
                parser.error("set AEGIS_PSEUDONYM_KEY to at least 32 private bytes")
            if args.min_failures < 2:
                parser.error("minimum failures must be at least two")
        if args.command == "watch":
            if args.interval < 10:
                parser.error("interval must be at least 10 seconds")
            while True:
                errors = consume(args)
                if args.once:
                    if errors:
                        raise SystemExit(1)
                    return
                time.sleep(args.interval)
        if not process(args, getattr(args, "input", None)):
            raise SystemExit(1)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except ERRORS:
        parser.error(
            "Check input format, batch integrity, output path and destination settings. "
            "Use a fresh output for incomplete batches. Synthetic delivery is disabled."
        )
