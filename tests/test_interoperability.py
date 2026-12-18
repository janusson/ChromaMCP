"""Executable interoperability example and response-contract checks."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests.test_server import _payload, _Wire
from tests.test_trend import (
    _observation,
    _series,
    _simple_observation,
    _write_trend,
)

_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLE = _ROOT / "examples" / "consume_trend_qc.py"


def _mcp_payload(tmp_path: Path, trend_path: Path) -> dict[str, Any]:
    client = _Wire(allowed_root=tmp_path)
    try:
        return _payload(client.call("trend_qc", {"reference": str(trend_path)}))
    finally:
        client.close()


def _run_example(
    *arguments: str, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_EXAMPLE), *arguments],
        input=stdin,
        text=True,
        capture_output=True,
        check=False,
    )


def test_downstream_consumer_example_uses_trend_payload_without_recomputing(
    tmp_path: Path,
) -> None:
    observations = []
    for index, height in enumerate([10.0, 10.1, 9.9, 10.0, 12.0], start=1):
        obs_id = f"interop{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, index, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 8.0, "upper": 11.0},
            )
        ],
        observations=observations,
        reference_ids=[f"interop{i}" for i in range(1, 5)],
        name="interop-trend.yaml",
    )
    payload = _mcp_payload(tmp_path, trend_path)
    assert payload["schema_version"] == "1.0"
    payload_path = tmp_path / "result.json"
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    by_file = _run_example(str(payload_path))
    assert by_file.returncode == 0, by_file.stderr
    consumer = json.loads(by_file.stdout)
    assert consumer["schema_version"] == "1.0"
    assert consumer["source"]["tool"] == "trend_qc"
    assert consumer["source"]["trend_sha256"] == payload["trend"]["sha256"]
    assert consumer["decision_domains"] == [
        "historical_statistical_control",
        "method_acceptance",
    ]
    assert "independence_note" in consumer
    findings = consumer["findings"]
    assert len(findings) == 2 * len(payload["series"][0]["observations"])
    last_control = findings[-2]
    last_acceptance = findings[-1]
    assert last_control["domain"] == "historical_statistical_control"
    assert last_control["observation_id"] == "interop5"
    assert last_control["status"] == "outside-control"
    assert last_control["flagged_rules"]
    assert last_control["flagged_rules"][0]["rule_id"] == (
        "individuals_moving_range_3sigma"
    )
    assert last_control["provenance"]["sequence_sha256"] is not None
    assert last_acceptance["domain"] == "method_acceptance"
    assert last_acceptance["status"] == "flag"
    assert last_acceptance["rule_id"] == "user_defined_limits"
    assert last_acceptance["reason"] == "above upper limit"

    by_stdin = _run_example("-", stdin=json.dumps(payload))
    assert by_stdin.returncode == 0, by_stdin.stderr
    assert json.loads(by_stdin.stdout) == consumer

    unsupported = dict(payload)
    unsupported["schema_version"] = "99.0"
    rejected = _run_example("-", stdin=json.dumps(unsupported))
    assert rejected.returncode == 1
    assert "unsupported ChromaMCP trend schema_version" in rejected.stderr
