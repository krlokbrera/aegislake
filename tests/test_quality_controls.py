"""Private local fixtures for integrity, privacy and operational reliability."""

import json
import os
import shutil
import stat

import pytest

from aegislake import delivery
from aegislake.dashboard_server import catalog
from aegislake.lake import ingest, write_json
from aegislake.operations import detect, verify_batch
from aegislake.scoring import score, verify_run


@pytest.fixture
def copy_reference(completed_run, tmp_path):
    return shutil.copytree(completed_run[1], tmp_path / "copy")


@pytest.fixture
def source(event, write_events):
    return write_events(
        [
            event
            | {
                "label": None,
                "event_id": f"event-{i}",
                "timestamp": f"2026-03-05T00:0{i}:00Z",
                "success": i == 5,
            }
            for i in range(6)
        ]
    )


@pytest.fixture
def batch(source, tmp_path):
    return detect(source, tmp_path / "out")


@pytest.mark.parametrize("change", ["missing", "extra", "redirect", "config", "parent", "packages"])
def test_reference_must_cover_inputs_and_outputs(copy_reference, change):
    directory = copy_reference
    manifest = directory / "manifest.json"
    meta = json.loads(manifest.read_text())
    if change == "missing":
        del meta["artifacts"]["report.html"]
    elif change == "extra":
        path = next((directory / "silver").rglob("*.parquet"))
        shutil.copyfile(path, path.with_name("unexpected.parquet"))
    elif change == "config":
        meta["config"]["synthetic"] = False
    elif change == "packages":
        meta["packages"] = {}
    elif change == "parent":
        (directory / "gold").rename(directory / "archive")
        (directory / "gold").symlink_to("archive", target_is_directory=True)
    else:
        path = directory / "report.html"
        path.rename(directory / "moved")
        path.symlink_to("moved")
    manifest.write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        verify_run(directory)


def test_reference_status_independent_of_scoring_marker(completed_run, source, tmp_path):
    run = score(completed_run[1], source, tmp_path / "scored", allow_domain_shift=True)
    marker = run / "scoring.json"
    meta = json.loads(marker.read_text())
    assert meta["synthetic_reference"] is True
    meta["synthetic_reference"] = False
    marker.write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        verify_batch(run)


@pytest.mark.parametrize("artifact", ["dashboard.json", "report.html", "mitre.html", "attack-mapping.json"])
def test_changed_artifacts_leave_live_catalog(batch, artifact):
    assert catalog(batch.parent)
    (batch / artifact).write_text((batch / artifact).read_text() + " ")
    assert not catalog(batch.parent)


def test_invalid_channel_does_not_hide_behind_success(batch, monkeypatch):
    monkeypatch.setenv("AEGIS_OPERATOR_URL", "https://operator.invalid/queue")
    monkeypatch.setenv("AEGIS_OPERATOR_TOKEN", "test-token")
    monkeypatch.delenv("AEGIS_SLACK_URL", raising=False)
    monkeypatch.setattr(delivery, "send", lambda *args: "accepted")
    rows, meta = delivery.project(batch)
    key = rows[0]["alert_id"]
    result = delivery.deliver(batch, ["operator", "slack"])
    assert result["invalid_targets"] == ["slack"] and result["accepted"] == 1
    assert delivery.notices(batch, meta["run_id"]) == {key: "partial"}
    monkeypatch.setenv("AEGIS_SLACK_URL", "https://hooks.slack.com/fixture")
    assert delivery.deliver(batch, ["slack"])["accepted"] == 1
    assert delivery.notices(batch, meta["run_id"]) == {key: "accepted"}


def test_deduplicated_receipt_tracks_second_batch(batch, source, monkeypatch):
    monkeypatch.setenv("AEGIS_OPERATOR_URL", "https://operator.invalid/queue")
    monkeypatch.setenv("AEGIS_OPERATOR_TOKEN", "test-token")
    monkeypatch.setattr(delivery, "send", lambda *args: "accepted")
    assert delivery.deliver(batch, ["operator"])["accepted"] == 1
    next_batch = detect(source, batch.parent, minimum=4)
    assert delivery.deliver(next_batch, ["operator"])["skipped"] == 1
    rows, meta = delivery.project(next_batch)
    assert delivery.notices(next_batch, meta["run_id"]) == {rows[0]["alert_id"]: "accepted"}


def test_invalid_dates_are_redacted(source, tmp_path):
    row = json.loads(source.read_text().splitlines()[0])
    row["timestamp"] = "private-fixture-value"
    with source.open("a") as out:
        out.write(json.dumps(row) + "\n")
    root = tmp_path / "check"
    _, quality = ingest(source, root)
    assert quality["rejected"] == 1
    assert "private-fixture-value" not in (root / "quarantine/rejected.json").read_text()


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_private_permissions_even_with_shared_umask(source, tmp_path, completed_run):
    previous = os.umask(0o022)
    try:
        path = score(completed_run[1], source, tmp_path / "scored", allow_domain_shift=True)
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        write_json(tmp_path / "summary.json", {"status": "ok"})
        assert stat.S_IMODE((tmp_path / "summary.json").stat().st_mode) == 0o600
    finally:
        os.umask(previous)


def test_atomic_writer_does_not_reuse_fixed_temporary(tmp_path):
    reserved = tmp_path / "state.json.tmp"
    reserved.write_text("original")
    write_json(tmp_path / "state.json", {"status": "ok"})
    assert reserved.read_text() == "original"


def test_invalid_input_isolated_from_other_batches(tmp_path, source, monkeypatch, capsys):
    import sys
    from aegislake.cli import main

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    root = tmp_path / "runs"
    (inbox / "a.jsonl").write_text("[" * 2000 + "]" * 2000)
    shutil.copyfile(source, inbox / "b.jsonl")
    monkeypatch.setattr(
        sys, "argv", ["aegislake", "watch", "--once", "--inbox", str(inbox), "--output", str(root)]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert len(catalog(root)) == 1
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["failed_batches"] == 1


def test_incomplete_graph_export_not_processed(tmp_path):
    from aegislake.adapters import adapt_entra

    path = tmp_path / "graph.json"
    path.write_text(json.dumps({"value": [], "@odata.nextLink": "next-page"}))
    with pytest.raises(ValueError, match="incomplete"):
        adapt_entra(path, tmp_path / "out.jsonl", b"x" * 32)


def test_repeated_json_fields_are_invalid(source, tmp_path):
    with source.open("a") as out:
        row = json.loads(source.read_text().splitlines()[0])
        row["event_id"] = "extra"
        out.write('{"success": true, ' + json.dumps(row)[1:] + "\n")
    _, quality = ingest(source, tmp_path / "events")
    assert quality["rejected"] == 1 and quality["accepted"] == 6


def test_interrupted_delivery_remains_visible_and_resumes(batch, monkeypatch):
    monkeypatch.setenv("AEGIS_OPERATOR_URL", "https://operator.invalid/queue")
    monkeypatch.setenv("AEGIS_OPERATOR_TOKEN", "test-token")
    monkeypatch.setenv("AEGIS_SLACK_URL", "https://hooks.slack.com/fixture")
    rows, meta = delivery.project(batch)
    key = rows[0]["alert_id"]
    calls = []

    def interrupted(target, *args):
        calls.append(target)
        if target == "slack":
            raise KeyboardInterrupt
        return "accepted"

    monkeypatch.setattr(delivery, "send", interrupted)
    with pytest.raises(KeyboardInterrupt):
        delivery.deliver(batch, ["operator", "slack"])
    assert delivery.notices(batch, meta["run_id"]) == {key: "partial"}
    monkeypatch.setattr(delivery, "send", lambda target, *args: calls.append(target) or "accepted")
    result = delivery.deliver(batch, ["operator", "slack"])
    assert result["skipped"] == 1 and calls == ["operator", "slack", "slack"]
    assert delivery.notices(batch, meta["run_id"]) == {key: "accepted"}


@pytest.mark.parametrize("damage", ["receipt", "missing", "content"])
def test_worker_reports_damaged_batch_without_replaying(tmp_path, source, monkeypatch, damage):
    import sys
    from aegislake.cli import main

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    root = tmp_path / "runs"
    shutil.copyfile(source, inbox / "input.jsonl")
    monkeypatch.setenv("AEGIS_OPERATOR_URL", "https://operator.invalid/queue")
    monkeypatch.setenv("AEGIS_OPERATOR_TOKEN", "test-token")
    calls = []
    monkeypatch.setattr(delivery, "send", lambda target, *args: calls.append(target) or "accepted")
    monkeypatch.setattr(
        sys,
        "argv",
        ["aegislake", "watch", "--once", "--inbox", str(inbox), "--output", str(root), "--send", "operator"],
    )
    main()
    directory = next(root.glob("ops-*"))
    if damage == "receipt":
        next((root / ".processed").glob("*.json")).write_text("{}")
    elif damage == "content":
        (directory / "dashboard.json").write_text("{}")
    else:
        directory.rename(tmp_path / "archived")
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1 and calls == ["operator"]


@pytest.mark.parametrize("payload", [b'{"code":0,"code":9}', b'{"code":false}', b'{"code":0}' + b" " * 65536])
def test_uncertain_splunk_receipt_is_not_success(batch, monkeypatch, payload):
    monkeypatch.setenv("AEGIS_SPLUNK_URL", "https://splunk.invalid/events")
    monkeypatch.setenv("AEGIS_SPLUNK_TOKEN", "test-token")

    class Response:
        status = 200

        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args):
            pass

        def getresponse(self):
            return self

        def read(self, n):
            return payload[:n]

        def close(self):
            pass

    monkeypatch.setattr(delivery.http.client, "HTTPSConnection", Response)
    assert delivery.deliver(batch, ["splunk"])["failed"] == 1


def test_private_adapted_export(tmp_path):
    from aegislake.adapters import adapt_entra

    path = tmp_path / "graph.json"
    path.write_text('{"value":[]}')
    output = tmp_path / "adapted.jsonl"
    adapt_entra(path, output, b"x" * 32)
    if os.name != "nt":
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        adapt_entra(path, output, b"x" * 32)
