"""Exercise ingestion through delivery without network access or real credentials."""

import json
from pathlib import Path
import sqlite3

import pandas as pd
import pytest

from aegislake import delivery
from aegislake.dashboard import read_snapshot
from aegislake.operations import detect
from aegislake.review import record_review
from aegislake.scoring import score


def series(user="local-only", success=True):
    return [
        dict(
            event_id=f"{user}-{i}",
            user=user,
            source="origin",
            destination="server",
            timestamp=f"2026-03-01T10:0{i}:00Z",
            success=i == 5,
            country="ES",
            mfa=None,
        )
        for i in range(6 if success else 5)
    ]


@pytest.fixture
def batch(write_events, tmp_path):
    source = write_events(series() + series("second", False))
    return detect(source, tmp_path / "runs")


@pytest.mark.parametrize(
    "change",
    [
        {"source": "elsewhere"},
        {"user": "new"},
        {"destination": "other"},
        {"timestamp": "2026-03-01T10:15:00Z"},
        {"timestamp": "2026-03-01T10:04:00Z"},
    ],
)
def test_no_critical_across_context_or_time(change, write_events, tmp_path):
    rows = series()
    rows[-1].update(change)
    directory = detect(write_events(rows), tmp_path / "runs")
    assert [a["severity"] for a in delivery.export_bi(directory)] == ["high"]


def test_replay_review_bi_and_mixed_precision(write_events, tmp_path):
    events = series()
    events[2]["timestamp"] = "2026-03-01T10:02:00.002Z"
    path = write_events([*events[::-1], events[0], {}])
    batch = detect(path, tmp_path / "runs")
    assert detect(path, batch.parent) == batch
    snap = read_snapshot(batch / "dashboard.json")
    assert snap["run"]["quality"] == dict(input_lines=8, accepted=6, rejected=1, duplicates=1)
    assert snap["alerts"][0]["severity"] == "critical"
    alert = snap["alerts"][0]["alert_id"]
    record_review(batch, alert, "false_positive", "analyst", "private note")
    rows = delivery.export_bi(batch)
    assert rows[0]["decision"] == "false_positive"
    assert pd.read_parquet(batch / "bi/alerts.parquet").to_dict("records") == rows
    assert list(pd.read_csv(batch / "bi/alerts.csv")) == delivery.FIELDS
    data = (batch / "bi/alerts.ndjson").read_text()
    assert json.loads(data) == rows[0]
    assert all(v not in data for v in ("local-only", "private note", "analyst", "server"))


def test_duplicate_is_not_an_extra_failure(write_events, tmp_path):
    events = series()
    events[0] = events[1]
    batch = detect(write_events(events), tmp_path / "runs")
    assert not delivery.export_bi(batch)
    assert list(pd.read_parquet(batch / "bi/alerts.parquet")) == delivery.FIELDS


@pytest.mark.parametrize("source_type", ["wazuh", "splunk", "entra"])
def test_adapter_pipeline(source_type, tmp_path, write_events):
    rows = []
    for i, r in enumerate(series()):
        if source_type == "wazuh":
            text = "Accepted publickey" if r["success"] else "Failed publickey"
            rows.append(
                dict(
                    timestamp=r["timestamp"],
                    decoder={"name": "sshd"},
                    agent={"name": "server"},
                    full_log=text + f" for local-only from 192.0.2.1 port {4000 + i}",
                )
            )
        elif source_type == "splunk":
            rows.append(
                dict(
                    result=dict(
                        event_id=r["event_id"],
                        _time=r["timestamp"],
                        user=r["user"],
                        src="origin",
                        dest="server",
                        action="success" if r["success"] else "failure",
                    )
                )
            )
        else:
            rows.append(
                dict(
                    id=r["event_id"],
                    createdDateTime=r["timestamp"],
                    userId=r["user"],
                    ipAddress="192.0.2.1",
                    resourceId="app",
                    status={"errorCode": int(not r["success"])},
                )
            )
    source = write_events(rows)
    if source_type == "entra":
        source.write_text(json.dumps({"value": rows}))
    directory = detect(source, tmp_path / "runs", format=source_type, key=b"x" * 32)
    assert delivery.project(directory)[0][0]["severity"] == "critical"
    for artifact in ("dashboard.html", "bronze/events.jsonl", "bi/alerts.ndjson"):
        assert "local-only" not in (directory / artifact).read_text()


@pytest.fixture
def receiver(monkeypatch):
    calls = []
    replies = []
    for target in delivery.TARGETS:
        host = "hooks.slack.com" if target == "slack" else target + ".invalid"
        prefix = "AEGIS_" + target.upper()
        monkeypatch.setenv(prefix + "_URL", f"https://{host}/sink")
        monkeypatch.setenv(prefix + "_TOKEN", "test-only")

    class Client:
        def __init__(self, host, port, timeout):
            self.host = host

        def request(self, method, path, body, headers):
            calls.append((self.host, method, path, json.loads(body), headers))

        def getresponse(self):
            self.status = replies.pop(0) if replies else 200
            return self

        def read(self, n):
            return b"ok" if self.host == "hooks.slack.com" else b'{"code":0}'

        def close(self):
            pass

    monkeypatch.setattr(delivery.http.client, "HTTPSConnection", Client)
    monkeypatch.setattr(delivery.time, "sleep", lambda delay: None)
    return calls, replies


def test_destinations_and_replay(batch, receiver):
    calls, _ = receiver
    targets = list(delivery.TARGETS)
    assert delivery.deliver(batch, targets)["accepted"] == 8
    assert delivery.deliver(batch, targets)["skipped"] == 8
    assert len(calls) == 8
    assert "local-only" not in str(calls)
    for host, method, path, body, headers in calls:
        if host == "elastic.invalid":
            assert method == "PUT" and path.endswith("/_doc/" + headers["Idempotency-Key"])
            assert headers["Authorization"] == "ApiKey test-only"
        if host == "splunk.invalid":
            assert "event" in body and headers["Authorization"] == "Splunk test-only"
        if host == "sentinel.invalid":
            assert len(body) == 1 and body[0]["TimeGenerated"] == body[0]["window_utc"]
        if host in {"operator.invalid", "hooks.slack.com"}:
            assert "CRITICAL" in body["text"] and "AUTH-01" in body["text"]


def test_retry_no_redirect_and_recovery(batch, receiver):
    calls, replies = receiver
    replies.extend([503, 429, 302])
    assert delivery.deliver(batch, ["operator"])["failed"] == 1
    assert len(calls) == 3
    assert delivery.deliver(batch, ["operator"])["accepted"] == 1
    assert len({c[-1]["Idempotency-Key"] for c in calls}) == 1
    with sqlite3.connect(batch.parent / "delivery.sqlite") as db:
        assert db.execute("SELECT attempts FROM sent").fetchone() == (4,)


def test_refuse_tamper_and_synthetic(batch, tmp_path, receiver):
    calls, _ = receiver
    (batch / "dashboard.json").write_text("{}")
    with pytest.raises(ValueError, match="integrity"):
        delivery.deliver(batch, ["operator"])
    sample = Path(__file__).parents[1] / "examples/operations/sample.jsonl"
    demo = detect(sample, tmp_path / "example", demo=True)
    with pytest.raises(ValueError, match="synthetic"):
        delivery.deliver(demo, ["operator"])
    assert not calls


def test_bad_destination_does_not_block_others(batch, receiver, monkeypatch):
    monkeypatch.setenv("AEGIS_SPLUNK_URL", "http://example.invalid")
    status = delivery.deliver(batch, ["splunk", "operator"])
    assert status["invalid_targets"] == ["splunk"] and status["accepted"] == 1


def test_feedback_suppresses_unneeded_page(batch, receiver):
    critical = delivery.project(batch)[0][0]
    record_review(batch, critical["alert_id"], "false_positive", "tester")
    assert delivery.deliver(batch, ["operator"])["accepted"] == 0
    assert not receiver[0]


def test_model_capacity_cannot_drop_critical(completed_run, write_events, tmp_path):
    _, ref = completed_run
    rows = [row for i in range(13) for row in series(f"demo-{i}")]
    path = score(ref, write_events(rows), tmp_path / "score", allow_domain_shift=True)
    result = delivery.project(path)[0]
    assert len(result) == 13 and all(a["severity"] == "critical" for a in result)
    with pytest.raises(ValueError, match="synthetic"):
        delivery.deliver(path, ["operator"])


def test_real_https_worker(tmp_path, monkeypatch, capsys):
    import http.server
    import shutil
    import ssl
    import subprocess
    import sys
    import threading
    from aegislake.cli import main
    from aegislake.dashboard_server import catalog

    if not shutil.which("openssl"):
        pytest.skip("OpenSSL CLI required to generate ephemeral local TLS fixture")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        capture_output=True,
        check=True,
    )
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    root = tmp_path / "runs"
    payloads = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payloads.append((self.path, self.headers.get("Authorization"), data))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"code":0}')

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Receiver) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"https://127.0.0.1:{server.server_port}"
            monkeypatch.setenv("SSL_CERT_FILE", str(cert))
            for dest in ["OPERATOR", "SPLUNK"]:
                monkeypatch.setenv(f"AEGIS_{dest}_URL", url + "/" + dest)
                monkeypatch.setenv(f"AEGIS_{dest}_TOKEN", "fixture")
            monkeypatch.setattr(
                sys,
                "argv",
                [
                    "aegislake",
                    "watch",
                    "--once",
                    "--inbox",
                    str(inbox),
                    "--output",
                    str(root),
                    "--send",
                    "splunk",
                    "operator",
                ],
            )
            pending = inbox / "batch.pending"
            pending.write_text("".join(json.dumps(r) + "\n" for r in series() + series("other", False)))
            main()
            assert not payloads
            pending.rename(inbox / "batch.jsonl")
            main()
            main()
            assert [v[0] for v in payloads] == ["/OPERATOR", "/SPLUNK", "/SPLUNK"]
            assert payloads[0][1] == "Bearer fixture"
            alert = payloads[0][2]
            assert alert["severity"] == "critical"
            assert "local-only" not in str(payloads)
            entry = catalog(root)[0]
            assert delivery.notices(entry["path"], alert["run_id"]) == {alert["alert_id"]: "accepted"}
            assert "fixture" not in capsys.readouterr().out
        finally:
            server.shutdown()
            worker.join(3)


def test_cli_failed_notice_can_be_retried(tmp_path, receiver, monkeypatch, write_events):
    import sys
    from aegislake.cli import main

    root = tmp_path / "output"
    calls, replies = receiver
    replies.extend([503] * 3)
    path = write_events(series())
    monkeypatch.setattr(
        sys,
        "argv",
        ["aegislake", "detect", "--input", str(path), "--output", str(root), "--send", "operator"],
    )
    with pytest.raises(SystemExit) as failure:
        main()
    assert failure.value.code == 1
    directory = next(root.glob("ops-*"))
    monkeypatch.setattr(sys, "argv", ["aegislake", "dispatch", "--run", str(directory), "--send", "operator"])
    main()
    main()
    assert len(calls) == 4


def test_review_and_receipt_reach_local_api(batch, receiver, monkeypatch):
    from http.client import HTTPConnection
    import sys
    import threading
    from aegislake.cli import main
    from aegislake.dashboard_server import catalog, create_server

    delivery.deliver(batch, ["operator"])
    alert = delivery.project(batch)[0][0]["alert_id"]
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "aegislake",
            "review",
            "--run",
            str(batch),
            "--reviewer",
            "private-alias",
            "--alert-id",
            alert,
            "--decision",
            "needs_context",
        ],
    )
    main()
    exported = pd.read_parquet(batch / "bi/alerts.parquet")
    assert exported.iloc[0].decision == "needs_context"
    assert "decision" not in read_snapshot(batch / "dashboard.json")["alerts"][0]
    with create_server(batch.parent, 0) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        try:
            key = catalog(batch.parent)[0]["key"]
            connection.request("GET", f"/api/runs/{key}/dashboard")
            payload = connection.getresponse().read()
            first = json.loads(payload)["alerts"][0]
            assert first["decision"] == "needs_context" and first["notice"] == "accepted"
            assert b"private-alias" not in payload
        finally:
            connection.close()
            server.shutdown()
            worker.join(3)


def test_refuse_nonzero_hec_code(batch, receiver, monkeypatch):
    client = delivery.http.client.HTTPSConnection
    monkeypatch.setattr(client, "read", lambda self, n: b'{"code":4}')
    assert delivery.deliver(batch, ["splunk"])["failed"] == 2


def test_synthetic_fixture_counts_and_contract(tmp_path):
    from collections import Counter

    root = Path(__file__).parents[1]
    sample = root / "examples/operations/sample.jsonl"
    batch = detect(sample, tmp_path / "synthetic", demo=True)
    records, _ = delivery.project(batch)
    schema = json.loads((root / "schemas/alert.schema.json").read_text())
    assert set(delivery.FIELDS) == set(schema["required"]) == set(schema["properties"])
    assert Counter(row["severity"] for row in records) == {"high": 9, "medium": 12, "critical": 3}
    with pytest.raises(ValueError, match="reserved"):
        detect(sample, tmp_path / "pilot")
