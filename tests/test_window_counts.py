"""Regression cases for grouped identity rules on canonical events."""

import pandas as pd

from aegislake.operations import signals


def events(rows):
    frame = pd.DataFrame(rows, columns=["timestamp", "source", "destination", "success"])
    frame["timestamp"] = pd.to_datetime(frame.timestamp, format="ISO8601", utc=True)
    frame["user"] = "sample"
    return frame


def test_strict_order_and_last_success_across_utc_boundary():
    frame = events(
        [
            ("2026-03-06T00:00:00Z", "a", "web", True),
            ("2026-03-05T23:59:59Z", "a", "web", False),
            ("2026-03-05T23:59:58Z", "a", "web", False),
            ("2026-03-06T00:59:58+01:00", "a", "web", True),
            ("2026-03-05T23:59:57Z", "a", "web", False),
        ]
    )
    original = frame.copy()
    (alert,) = signals(frame, minimum=2).values()
    assert alert["rule_id"] == "AUTH-02"
    assert alert["reasons"][0].startswith("3 failed")
    pd.testing.assert_frame_equal(original, frame)
    frame.loc[0, "timestamp"] = pd.Timestamp("2026-03-05T23:59:59Z")
    (alert,) = signals(frame, minimum=2).values()
    assert alert["rule_id"] == "AUTH-01"
    assert alert["reasons"][0].startswith("2 failures")


def test_count_distinct_destinations_without_pooling_failures():
    frame = events(
        [
            ("2026-03-05T23:45:00Z", "a", "one", False),
            ("2026-03-05T23:45:01Z", "b", "one", False),
            ("2026-03-05T23:45:02Z", "b", "two", False),
            ("2026-03-05T23:45:03Z", "b", "three", True),
            ("2026-03-05T23:45:04Z", "b", "four", True),
        ]
    )
    assert not signals(frame.iloc[:-1], minimum=2)
    (alert,) = signals(frame, minimum=2).values()
    assert alert["rule_id"] == "AUTH-03"
    assert alert["attack_hypotheses"] == ["T1078"]


def test_success_does_not_transfer_across_source_destination_or_identity():
    frame = events(
        [
            ("2026-03-05T23:45:00Z", "a", "one", False),
            ("2026-03-05T23:45:01Z", "a", "one", False),
            ("2026-03-05T23:45:02Z", "b", "one", True),
            ("2026-03-05T23:45:03Z", "a", "two", True),
            ("2026-03-05T23:45:04Z", "a", "one", True),
        ]
    )
    frame.loc[4, "user"] = "other"
    (alert,) = signals(frame, minimum=2).values()
    assert alert["rule_id"] == "AUTH-02"
