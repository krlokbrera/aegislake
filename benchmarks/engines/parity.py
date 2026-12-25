"""Compare decisions against the installed rc2 for unordered synthetic inputs."""

from datetime import datetime, timedelta, timezone
from random import Random
import pandas as pd
from aegislake.operations import signals
from variants import detector


def sample(seed):
    rng = Random(seed)
    origin = datetime(2026, 3, 5, 23, 45, tzinfo=timezone.utc)
    rows = []
    for i in range(24):
        for j in range(40):
            minute = rng.choice([0, 5, 14, 15, 16, 29])
            stamp = origin + timedelta(minutes=minute, microseconds=rng.choice([0, 0, 1, 1000]))
            rows.append(
                (
                    f"ü-{i}",
                    f"s-{rng.randrange(1 + i % 3)}",
                    f"d-{rng.randrange(1 + i % 6)}",
                    stamp,
                    rng.random() < 0.30,
                )
            )
    rng.shuffle(rows)
    return pd.DataFrame(rows, columns=["user", "source", "destination", "timestamp", "success"])


if __name__ == "__main__":
    for seed in range(5):
        events = sample(seed)
        for threshold in (2, 5, 9):
            original = signals(events, threshold)
            for name in ("pandas", "duckdb", "cpp"):
                candidate = detector(name)(events, threshold)
                assert original == candidate, (seed, threshold, name)
    print("45 equality checks passed")
