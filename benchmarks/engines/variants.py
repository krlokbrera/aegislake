"""Only replace the group aggregation. Use the same rule and evidence builder."""

import ctypes
from pathlib import Path

import numpy as np
import pandas as pd

from aegislake.review import alert_id


def pandas(events):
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


def sql(events):
    import duckdb

    with duckdb.connect(config={"threads": 1}) as con:
        con.execute("SET TimeZone='UTC'")
        con.register("events", events[["user", "source", "destination", "timestamp", "success"]])
        frame = (
            con.sql("""
          WITH src AS (
            SELECT *,time_bucket(INTERVAL '15 minutes',timestamp) AS bucket FROM events
          ), timed AS (
            SELECT *, max(timestamp) FILTER (WHERE success) OVER
             (PARTITION BY "user", bucket, source, destination) AS last_success FROM src
          ), pairs AS (
            SELECT "user", bucket, source, destination,
              count(*) FILTER (WHERE NOT success) AS failures,
              count(*) FILTER (WHERE NOT success AND timestamp < last_success) AS prior_failures
            FROM timed GROUP BY ALL
          )
          SELECT "user",bucket,max(failures),max(prior_failures),count(DISTINCT destination)
          FROM pairs GROUP BY ALL
        """)
            .to_arrow_table()
            .to_pandas()
        )
    return frame.itertuples(index=False, name=None)


def cpp(events):
    lib = ctypes.CDLL(str(Path(__file__).with_name("windows.so")))
    matrix = np.ctypeslib.ndpointer(dtype=np.int64, ndim=2, flags=("C_CONTIGUOUS", "ALIGNED"))
    lib.aggregate.argtypes = [matrix, ctypes.c_int64, matrix]
    lib.aggregate.restype = ctypes.c_int64
    users, idx = pd.factorize(events.user)
    buckets = events.timestamp.dt.floor("15min").astype("int64")
    rows = np.column_stack(
        [
            users,
            buckets,
            pd.factorize(events.source)[0],
            pd.factorize(events.destination)[0],
            events.timestamp.astype("int64"),
            events.success,
        ]
    ).astype(np.int64, order="C", copy=False)
    output = np.empty((len(events), 5), dtype=np.int64)
    unit = events.timestamp.dt.unit
    count = lib.aggregate(rows, len(rows), output)
    if not 0 <= count <= len(rows):
        raise RuntimeError("native aggregation failed")
    return (
        (idx[u], pd.Timestamp(int(t), unit=unit, tz="UTC"), int(p), int(r), int(d))
        for u, t, p, r, d in output[:count]
    )


def detector(engine):
    aggregate = {"duckdb": sql, "cpp": cpp, "pandas": pandas}[engine]

    def signals(events, minimum=5):
        if type(minimum) is not int or minimum < 2:
            raise ValueError("minimum failures must be at least two")
        result = {}
        for user, stamp, peak, recovered, destinations in aggregate(events):
            if recovered >= minimum:
                level, rule = "critical", "AUTH-01"
                reason = (
                    f"{recovered} failures followed by success from the same source to the same destination."
                )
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

    return signals
