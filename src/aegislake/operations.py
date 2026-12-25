"""Deterministic batch detections. No supervised reference required."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from aegislake import __version__
from aegislake.adapters import adapt_entra, pseudonym
from aegislake.contracts import strict_json, canonical_event
from aegislake.dashboard import read_snapshot
from aegislake.lake import file_sha256, ingest, write_json
from aegislake.report import render_report
from aegislake.review import alert_id
from aegislake.wazuh import adapt_alerts


def adapt_splunk(source, destination, key):
    """One JSON result per line, with explicit aliases from the saved search."""
    with source.open(encoding="utf-8") as incoming, destination.open("x", encoding="utf-8") as output:
        for line in incoming:
            item = strict_json(line)
            row = item.get("result", item)
            if row["action"] not in ("success", "failure"):
                raise ValueError("unrecognized action")
            mapped = {}
            for name, alias in [
                ("event_id", "event_id"),
                ("user", "user"),
                ("source", "src"),
                ("destination", "dest"),
            ]:
                if not isinstance(row[alias], str) or not row[alias].strip():
                    raise ValueError("missing field")
                mapped[name] = pseudonym(row[alias], key, name)
            event = canonical_event(
                dict(
                    mapped,
                    timestamp=row["_time"],
                    success=row["action"] == "success",
                    mfa=None,
                    country="unknown",
                )
            )
            output.write(json.dumps(event) + "\n")


def _window_counts(events):
    """Aggregate once per context, then once per identity and UTC window."""
    # Narrow projection avoids copying the rest of the lake columns for each group.
    frame = events[["user", "source", "destination", "timestamp", "success"]].copy()
    frame["bucket"] = frame.timestamp.dt.floor("15min")
    keys = ["user", "bucket", "source", "destination"]
    frame["last"] = frame.timestamp.where(frame.success)
    last = frame.groupby(keys, sort=False, observed=True)["last"].transform("max")
    frame["failed"] = ~frame.success
    frame["before"] = frame.failed & (frame.timestamp < last)
    sequences = frame.groupby(keys, sort=False, observed=True, as_index=False)[["failed", "before"]].sum()
    windows = sequences.groupby(["user", "bucket"], sort=False, observed=True, as_index=False).agg(
        peak=("failed", "max"), recovered=("before", "max"), destinations=("destination", "nunique")
    )
    return windows.itertuples(index=False, name=None)


def signals(events, minimum=5):
    """Require a strictly later success on the same source, destination and identity."""
    if type(minimum) is not int or minimum < 2:
        raise ValueError("minimum failures must be at least two")
    result = {}
    for user, stamp, peak, recovered, destinations in _window_counts(events):
        if recovered >= minimum:
            level, rule = "critical", "AUTH-01"
            reason = f"{recovered} failures followed by success from the same source to the same destination."
        elif peak >= minimum:
            level, rule = "high", "AUTH-02"
            reason = f"{peak} failed sign-ins from one source to one destination."
        elif destinations >= 4:
            level, rule = "medium", "AUTH-03"
            reason = f"Sign-in activity reached {destinations} distinct destinations."
        else:
            continue
        start = stamp.isoformat()
        identifier = alert_id(user, start)
        result[identifier] = {
            "alert_id": identifier,
            "user": user,
            "window_start": start,
            "window_end": (stamp + pd.Timedelta(minutes=15)).isoformat(),
            "severity": level,
            "rule_id": rule,
            "model": "identity_rules",
            "score": {"critical": 1.0, "high": 0.75, "medium": 0.5}[level],
            "reasons": [reason],
            "attack_hypotheses": ["T1078"] if destinations >= 4 else [],
            "next_steps": [
                "Check the session with the owner and correlate endpoint activity.",
                "Record a human decision before any containment.",
            ],
            "action": "human_review",
        }
    return result


def batch_identity(digest, format, minimum, demo, key):
    settings = {"version": __version__, "format": format, "minimum": minimum, "synthetic": demo}
    if format != "canonical" and len(key) < 32:
        raise ValueError("adapter key required")
    if format != "canonical":
        # Key rotation must not reuse a snapshot from a previous identity namespace.
        settings["namespace"] = pseudonym(digest, key, "batch")
    token = hashlib.sha256((digest + json.dumps(settings, sort_keys=True)).encode()).hexdigest()[:20]
    return "ops-" + token, settings


def detect(source: Path, output: Path, *, format="canonical", key=b"", minimum=5, demo=False):
    if source.is_symlink() or not source.is_file() or output.is_symlink():
        raise ValueError("invalid input or output path")
    digest = file_sha256(source)
    name, settings = batch_identity(digest, format, minimum, demo, key)
    final = output / name
    pending = output / (name + ".partial")
    if final.exists():
        _, marker = verify_batch(final)
        if (
            marker["run_id"] != name
            or marker["input_sha256"] != digest
            or marker["synthetic_reference"] is not demo
        ):
            raise ValueError("unexpected batch")
        return final
    pending.mkdir(mode=0o700, parents=True)
    stats = {}
    adapted = pending / "adapted.jsonl"
    if format == "canonical":
        adapted = source
    elif format == "wazuh":
        stats = adapt_alerts(source, adapted, key)
    elif format == "entra":
        adapt_entra(source, adapted, key)
    elif format == "splunk":
        adapt_splunk(source, adapted, key)
    else:
        raise ValueError("unknown source")
    events, quality = ingest(adapted, pending)
    if file_sha256(source) != digest or (
        format == "canonical" and file_sha256(pending / "bronze/events.jsonl") != digest
    ):
        raise ValueError("source changed")
    if events.event_id.str.startswith("sample-").any() and not demo:
        raise ValueError("reserved sample ids require --demo")
    if events.label.notna().any():
        raise ValueError("use run for labeled events")
    alerts = list(signals(events, minimum).values())
    alerts.sort(key=lambda a: (-a["score"], a["alert_id"]))
    report = {
        "run_id": name,
        "champion": "identity_rules",
        "capacity": None,
        "test": {},
        "quality": quality,
        "adapter": stats,
        "config": settings,
        "operational": True,
        "data_notice": (
            "Synthetic exercise. External delivery disabled."
            if demo
            else "Rules applied to an unlabeled batch. Confirm findings with the identity owner."
        ),
        "split_boundaries": {
            "test_first_window": events.timestamp.min().floor("15min").isoformat(),
            "test_last_window_end": (
                events.timestamp.max().floor("15min") + pd.Timedelta(minutes=15)
            ).isoformat(),
        },
    }
    write_json(pending / "gold/alerts.json", alerts)
    finish_batch(
        pending,
        report,
        alerts,
        {
            "input_sha256": digest,
            "synthetic_reference": demo,
            "metrics": None,
            "alerts": len(alerts),
            "quality": quality,
        },
    )
    pending.rename(final)
    return final


DISPLAY_FILES = (
    "report.html",
    "mitre.html",
    "attack-mapping.json",
    "dettect-techniques.yaml",
    "dashboard.html",
    "dashboard.json",
    "report.json",
)


def finish_batch(directory, report, alerts, marker):
    report = dict(report, synthetic_reference=marker["synthetic_reference"])
    render_report(directory, report, alerts, kind="scoring")
    marker = dict(
        marker,
        run_id=report["run_id"],
        dashboard_sha256=file_sha256(directory / "dashboard.json"),
        artifacts={name: file_sha256(directory / name) for name in DISPLAY_FILES},
        alerts_sha256=file_sha256(directory / "gold/alerts.json"),
    )
    from aegislake.delivery import export_bi

    export_bi(directory, initial=(read_snapshot(directory / "dashboard.json"), marker))
    write_json(directory / "scoring.json", marker)


def verify_batch(directory):
    if directory.is_symlink() or directory.name.endswith(".partial"):
        raise ValueError("invalid batch")
    for name in ("scoring.json", "dashboard.json", "gold", "gold/alerts.json"):
        if (directory / name).is_symlink():
            raise ValueError("invalid path")
    if not (directory / "scoring.json").is_file() or not (directory / "gold/alerts.json").is_file():
        raise ValueError("incomplete batch")
    meta = strict_json((directory / "scoring.json").read_bytes())
    if not isinstance(meta, dict) or not isinstance(meta.get("artifacts"), dict):
        raise ValueError("unverified batch format")
    hashes = meta["artifacts"]
    for name in DISPLAY_FILES:
        artifact = directory / name
        if artifact.is_symlink() or not artifact.is_file() or hashes.get(name) != file_sha256(artifact):
            raise ValueError("batch integrity check failed")
    report = strict_json((directory / "report.json").read_bytes())
    if (
        type(meta.get("synthetic_reference")) is not bool
        or report.get("synthetic_reference") is not meta["synthetic_reference"]
        or report["run_id"] != meta["run_id"]
        or report["quality"] != meta["quality"]
    ):
        raise ValueError("batch provenance mismatch")
    path = directory / "dashboard.json"
    if meta["dashboard_sha256"] != hashes["dashboard.json"] or meta["alerts_sha256"] != file_sha256(
        directory / "gold/alerts.json"
    ):
        raise ValueError("batch integrity check failed")
    data = read_snapshot(path)
    if data["run"]["data_kind"] == "synthetic" and meta.get("synthetic_reference") is not True:
        raise ValueError("synthetic batch provenance mismatch")
    if (
        meta["run_id"] != data["run"]["run_id"]
        or data["run"]["kind"] != "scoring"
        or meta["alerts"] != len(data["alerts"])
    ):
        raise ValueError("inconsistent batch")
    return data, meta
