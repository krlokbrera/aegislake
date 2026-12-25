"""Allowlisted BI projection and restartable, opt-in HTTPS delivery."""

import hashlib
import http.client
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime
from urllib.parse import urlsplit

import pandas as pd

from aegislake.contracts import strict_json


FIELDS = [
    "schema_version",
    "run_id",
    "alert_id",
    "window_utc",
    "severity",
    "rule_id",
    "score",
    "techniques",
    "synthetic_reference",
    "decision",
]
TARGETS = {"operator": "Bearer", "slack": "", "splunk": "Splunk", "elastic": "ApiKey", "sentinel": "Bearer"}


def decisions(directory):
    path = directory / "reviews.sqlite"
    if path.is_symlink():
        raise ValueError("invalid ledger path")
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return dict(db.execute("SELECT alert_id,decision FROM reviews ORDER BY id"))


def project(directory, initial=None):
    if initial is None:
        from aegislake.operations import verify_batch

        initial = verify_batch(directory)
    data, meta = initial
    reviews = decisions(directory)
    rows = []
    for alert in data["alerts"]:
        key = alert["alert_id"]
        if not re.fullmatch("[a-f0-9]{24}", key) or not re.fullmatch(
            "(ops|score)-[a-f0-9]{20}", meta["run_id"]
        ):
            raise ValueError("invalid identifiers")
        decision = reviews.get(key, "pending")
        if decision not in {"pending", "true_positive", "false_positive", "needs_context"}:
            raise ValueError("invalid review")
        rows.append(
            {
                "schema_version": "1",
                "run_id": meta["run_id"],
                "alert_id": key,
                "window_utc": alert["window_start"],
                "severity": alert["severity"],
                "rule_id": alert["rule_id"],
                "score": alert["score"],
                "techniques": "|".join(
                    t for t in alert["attack_hypotheses"] if re.fullmatch(r"T\d{4}(?:\.\d{3})?", t)
                ),
                "synthetic_reference": meta["synthetic_reference"] is not False,
                "decision": decision,
            }
        )
    return rows, meta


def export_bi(directory, initial=None):
    rows, _ = project(directory, initial)
    frame = pd.DataFrame(rows, columns=FIELDS).astype(
        {k: "string" for k in FIELDS if k not in ("score", "synthetic_reference")}
    )
    frame = frame.astype({"score": "float64", "synthetic_reference": "bool"})
    folder = directory / "bi"
    if folder.is_symlink():
        raise ValueError("invalid BI folder")
    folder.mkdir(exist_ok=True, mode=0o700)
    for ext in ("csv", "parquet", "ndjson"):
        path = folder / ("alerts." + ext)
        tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        if ext == "csv":
            frame.to_csv(tmp, index=False)
        elif ext == "parquet":
            frame.to_parquet(tmp, index=False)
        else:
            tmp.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        tmp.replace(path)
    return rows


def config(target):
    prefix = "AEGIS_" + target.upper()
    url = os.environ.get(prefix + "_URL", "")
    token = os.environ.get(prefix + "_TOKEN", "")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.fragment
        or not url.isascii()
        or any(not c.isprintable() or c.isspace() for c in url)
        or "\\" in url
        or (
            target != "slack"
            and (not token or not token.isascii() or any(not c.isprintable() or c.isspace() for c in token))
        )
    ):
        raise ValueError("set a valid HTTPS URL and token for " + target)
    if not parsed.path.strip("/") or parsed.port == 0:
        raise ValueError("expected an explicit delivery path and valid port")
    if target == "slack" and parsed.hostname not in {"hooks.slack.com", "hooks.slack-gov.com"}:
        raise ValueError("invalid Slack host")
    return parsed, token


def send(target, settings, row, delivery_id):
    url, token = settings
    method, path, body = "POST", url.path or "/", row
    if target == "splunk":
        body = {
            "event": row,
            "sourcetype": "aegislake:alert",
            "time": datetime.fromisoformat(row["window_utc"]).timestamp(),
        }
    elif target == "elastic":
        method, path = "PUT", path.rstrip("/") + "/_doc/" + delivery_id
        body = {**row, "@timestamp": row["window_utc"]}
    elif target == "sentinel":
        body = [{**row, "TimeGenerated": row["window_utc"]}]
    elif target in {"slack", "operator"}:
        message = (
            f"AegisLake CRITICAL • {row['rule_id']} • {row['window_utc']} • "
            f"Review alert {row['alert_id']} in batch {row['run_id']}. "
            "Verify the session with the owner and check endpoint evidence."
        )
        body = {"text": message} if target == "slack" else dict(row, text=message, action="human_review")
    if url.query:
        path += "?" + url.query
    headers = {"Content-Type": "application/json", "Idempotency-Key": delivery_id}
    if TARGETS[target]:
        headers["Authorization"] = TARGETS[target] + " " + token
    with closing(http.client.HTTPSConnection(url.hostname, url.port, timeout=8)) as client:
        client.request(method, path, json.dumps(body).encode(), headers)
        response = client.getresponse()
        payload = response.read(65537)
        if response.status == 429 or response.status >= 500:
            return "retry"
        if len(payload) > 65536 or not 200 <= response.status < 300:
            return "failed"
        if target == "splunk":
            answer = strict_json(payload)
            if not isinstance(answer, dict):
                return "failed"
            code = answer.get("code")
            if type(code) is not int or code != 0:
                return "failed"
        if target == "slack" and payload.strip() != b"ok":
            return "failed"
        return "accepted"


def requires_notice(row):
    return row["severity"] == "critical" and row["decision"] != "false_positive"


def deliver(directory, targets):
    rows, meta = project(directory)
    if meta["synthetic_reference"] is not False:
        raise ValueError("synthetic delivery disabled")
    if (directory.parent / "delivery.sqlite").is_symlink():
        raise ValueError("invalid delivery database")
    stats = {"accepted": 0, "failed": 0, "skipped": 0}
    # One state database per source/tenant root. Never store secrets, URLs or response text.
    (directory.parent / "delivery.sqlite").touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(directory.parent / "delivery.sqlite", timeout=40)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS sent (id TEXT PRIMARY KEY, target TEXT, "
            "status TEXT, attempts INTEGER, updated TEXT, alert TEXT, batch TEXT)"
        )
        # A delivery may satisfy several batches. Track each requested channel independently.
        db.execute(
            "CREATE TABLE IF NOT EXISTS routes (batch TEXT, alert TEXT, target TEXT, delivery_id TEXT, "
            "PRIMARY KEY (batch, alert, target))"
        )
        plan = {}
        for target in sorted(set(targets), key=lambda t: (t not in ("operator", "slack"), t)):
            try:
                settings = config(target)
            except ValueError:
                stats.setdefault("invalid_targets", []).append(target)
                settings = None
            fingerprint = hashlib.sha256(settings[0].geturl().encode()).hexdigest() if settings else None
            plan[target] = (settings, fingerprint)

        # Commit the whole human notification plan before the first network request.
        # An interrupted fan-out must never appear fully acknowledged.
        with db:
            for target, (_, fingerprint) in plan.items():
                if target not in {"operator", "slack"}:
                    continue
                db.executemany(
                    "INSERT INTO routes VALUES (?,?,?,?) ON CONFLICT(batch,alert,target) "
                    "DO UPDATE SET delivery_id=excluded.delivery_id",
                    (
                        (
                            row["run_id"],
                            row["alert_id"],
                            target,
                            delivery_key(target, fingerprint, row) if fingerprint else None,
                        )
                        for row in rows
                        if requires_notice(row)
                    ),
                )
        for target, (settings, fingerprint) in plan.items():
            if settings is None:
                continue
            for row in rows:
                if target in {"operator", "slack"} and not requires_notice(row):
                    continue
                key = delivery_key(target, fingerprint, row)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM sent WHERE id=? AND status='accepted'", (key,)).fetchone():
                        stats["skipped"] += 1
                        continue
                    for attempt in range(3):
                        try:
                            result = send(target, settings, row, key)
                        except (OSError, http.client.HTTPException):
                            result = "retry"
                        except (ValueError, AttributeError):
                            result = "failed"
                        if result != "retry" or attempt == 2:
                            break
                        time.sleep(2**attempt)
                    status = "accepted" if result == "accepted" else "failed"
                    stats[status] += 1
                    db.execute(
                        "INSERT INTO sent VALUES (?,?,?,?,CURRENT_TIMESTAMP,?,?) ON CONFLICT(id) "
                        "DO UPDATE SET status=excluded.status, attempts=attempts+excluded.attempts,"
                        "updated=CURRENT_TIMESTAMP",
                        (key, target, status, attempt + 1, row["alert_id"], row["run_id"]),
                    )
    return stats


def delivery_key(target, fingerprint, row):
    identity = "|".join((target, fingerprint, row["alert_id"], row["rule_id"], row["severity"]))
    return hashlib.sha256(identity.encode()).hexdigest()


def notices(directory, run_id):
    path = directory.parent / "delivery.sqlite"
    if path.is_symlink():
        raise ValueError("invalid ledger path")
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='routes'").fetchone():
            return dict(
                db.execute(
                    "SELECT r.alert, CASE WHEN count(*)=sum(s.status IS 'accepted') THEN 'accepted' "
                    "WHEN sum(s.status IS 'accepted')>0 THEN 'partial' ELSE 'failed' END "
                    "FROM routes r LEFT JOIN sent s ON r.delivery_id=s.id WHERE r.batch=? GROUP BY r.alert",
                    (run_id,),
                )
            )
        # Legacy ledgers have no record of misconfigured channels.
        return {}
