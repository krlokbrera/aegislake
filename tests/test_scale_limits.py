"""Capacity limits must never publish a silently truncated or half-finished batch."""

from pathlib import Path

import pytest

from aegislake import dashboard, operations
from aegislake.dashboard_server import catalog


@pytest.mark.parametrize(
    ("limit", "value", "message"),
    [("MAX_ALERTS", 23, "alert windows"), ("MAX_BYTES", 100, "20 MiB")],
)
def test_over_budget_batch_stays_hidden(monkeypatch, tmp_path, limit, value, message):
    source = Path(__file__).resolve().parents[1] / "examples/operations/sample.jsonl"
    monkeypatch.setattr(dashboard, limit, value)
    with pytest.raises(ValueError, match=message):
        operations.detect(source, tmp_path, demo=True)
    (pending,) = tmp_path.iterdir()
    assert pending.name.endswith(".partial")
    assert not (pending / "scoring.json").exists()
    assert catalog(tmp_path) == []


def test_exact_alert_budget_is_inclusive(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples/operations/sample.jsonl"
    monkeypatch.setattr(dashboard, "MAX_ALERTS", 24)
    batch = operations.detect(source, tmp_path, demo=True)
    data, marker = operations.verify_batch(batch)
    assert len(data["alerts"]) == marker["alerts"] == 24
    assert catalog(tmp_path)[0]["path"] == batch
