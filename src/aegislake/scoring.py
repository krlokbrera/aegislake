"""Unlabeled batch scoring from an integrity-checked reference; no pickle loading."""

from __future__ import annotations

import importlib.metadata
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from aegislake import __version__
from aegislake.contracts import strict_json
from aegislake.evaluation import queue_mask
from aegislake.features import build_features
from aegislake.lake import file_sha256, ingest, write_json
from aegislake.models import Models, explain
from aegislake.review import alert_id


REQUIRED_ARTIFACTS = {
    "report.html", "report.json", "dashboard.html", "dashboard.json", "mitre.html",
    "quality.json", "quarantine/rejected.json", "attack-mapping.json", "dettect-techniques.yaml",
    "gold/alerts.json", "bronze/events.jsonl", "gold/test_features.parquet",
    "gold/train_features.parquet", "gold/validation_features.parquet",
}
REFERENCE_PACKAGES = {"duckdb", "numpy", "pandas", "pyarrow", "scikit-learn"}


def verify_run(run_dir: Path) -> dict:
    marker = run_dir / "manifest.json"
    if run_dir.is_symlink() or marker.is_symlink() or run_dir.name.endswith(".partial"):
        raise ValueError("invalid reference")
    manifest = strict_json(marker.read_bytes())
    config = manifest["config"]
    if config["version"] != __version__:
        raise ValueError("reference code version differs")
    artifacts = manifest["artifacts"]
    if not REQUIRED_ARTIFACTS.issubset(artifacts) or set(manifest["packages"]) != REFERENCE_PACKAGES:
        raise ValueError("incomplete reference")
    for relative, digest in artifacts.items():
        name = Path(relative)
        if not name.parts or name.anchor or ".." in name.parts or name.as_posix() != relative:
            raise ValueError("invalid manifest path")
        path = run_dir
        for part in name.parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("invalid manifest path")
        if not path.is_file() or file_sha256(path) != digest:
            raise ValueError("reference integrity check failed")
    silver = run_dir / "silver"
    if silver.is_symlink() or not silver.is_dir():
        raise ValueError("invalid silver directory")
    observed = set()
    for path in silver.rglob("*"):
        if path.is_symlink():
            raise ValueError("invalid silver path")
        if not path.is_dir():
            observed.add(path.relative_to(run_dir).as_posix())
    expected = {key for key in artifacts if key.startswith("silver/")}
    if not observed or observed != expected:
        raise ValueError("unverified silver data")
    report = strict_json((run_dir / "report.json").read_bytes())
    if report["config"] != config or type(config["synthetic"]) is not bool:
        raise ValueError("reference provenance mismatch; only synthetic demonstrations may be published")
    digest = artifacts["bronze/events.jsonl"]
    run_id = hashlib.sha256((digest + json.dumps(config, sort_keys=True)).encode()).hexdigest()[:20]
    if manifest["run_id"] != run_id or report["run_id"] != run_id or manifest["input_sha256"] != digest:
        raise ValueError("inconsistent reference identity")
    return manifest


def score(reference: Path, source: Path, destination: Path, *, allow_domain_shift: bool = False) -> Path:
    manifest = verify_run(reference)
    for package, expected in manifest["packages"].items():
        if importlib.metadata.version(package) != expected:
            raise ValueError("reference dependency versions differ; reproduce its environment first")
    report = json.loads((reference / "report.json").read_text(encoding="utf-8"))
    if manifest["config"]["synthetic"] and not allow_domain_shift:
        raise ValueError("synthetic-trained reference requires explicit --allow-domain-shift for new data")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    events, quality = ingest(source, destination)
    if events.label.notna().any() or events.event_id.str.startswith("sample-").any():
        raise ValueError("future scoring requires unlabeled non-demo data")
    test = pd.read_parquet(reference / "gold" / "test_features.parquet")
    if events["timestamp"].min() < test["window_end"].max():
        raise ValueError("new scoring data must start after the reference test period ends")
    train = pd.read_parquet(reference / "gold" / "train_features.parquet")
    train_end = pd.Timestamp(report["split_boundaries"]["train_last_window_end"])
    history = pd.read_parquet(reference / "silver")
    history = history.loc[history["timestamp"] < train_end]
    features = build_features(pd.concat([history, events], ignore_index=True), train_end)
    features = features.loc[features["window_start"] >= events["timestamp"].min().floor("15min")].copy()
    models = Models.fit(train, manifest["config"]["seed"])
    champion = report["champion"]
    scores = models.score(features)[champion]
    threshold = report["validation"][champion]["threshold"]
    selected = queue_mask(features, scores, threshold, report["capacity"])
    alerts = []
    for pos, (_, row) in enumerate(features.iterrows()):
        if selected[pos]:
            user, stamp = str(row["user"]), row["window_start"].isoformat()
            alerts.append({
                "alert_id": alert_id(user, stamp), "user": user, "window_start": stamp,
                "window_end": row["window_end"].isoformat(),
                "score": float(scores[pos]), "model": champion, **explain(row),
            })
    (destination / "gold").mkdir()
    features.to_parquet(destination / "gold" / "scored_features.parquet", index=False)
    from aegislake.operations import finish_batch, signals

    # Apply independent policy to all windows. Keep ML ranks for overlapping findings.
    findings = signals(events)
    for alert in alerts:
        match = findings.pop(alert["alert_id"], None)
        if match:
            alert.update(severity=match["severity"], rule_id=match["rule_id"])
            alert["reasons"] = match["reasons"] + alert["reasons"]
    alerts.extend(findings.values())
    write_json(destination / "gold" / "alerts.json", alerts)
    input_hash = file_sha256(destination / "bronze/events.jsonl")

    scoring_report = {
        "run_id": "score-" + hashlib.sha256((manifest["run_id"] + input_hash).encode()).hexdigest()[:20],
        "champion": champion,
        "capacity": report["capacity"], "test": {}, "quality": quality,
        "config": {"synthetic": False, "version": __version__},
        "data_notice": ("UNLABELED SCORING BATCH. Effectiveness is unmeasured. "
                        + ("Synthetic-trained reference; domain shift was explicitly allowed."
                           if manifest["config"]["synthetic"] else "Reference collection scope requires review.")),
        "split_boundaries": {"test_first_window": features["window_start"].min().isoformat(),
                             "test_last_window_end": features["window_end"].max().isoformat()},
    }
    scoring_report["operational"] = True
    # The local explorer discovers scoring batches only after this completion marker exists.
    finish_batch(destination, scoring_report, alerts, {
        "reference_run_id": manifest["run_id"], "input_sha256": input_hash,
        "alerts": len(alerts), "windows": len(features), "quality": quality,
        "warning": "Experimental offline scoring. Domain shift requires separate validation.",
        "metrics": None, "synthetic_reference": manifest["config"]["synthetic"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return destination
