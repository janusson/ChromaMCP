#!/usr/bin/env python3
"""Consume a ChromaMCP ``trend_qc`` JSON result without recomputing it.

Usage:
    python examples/consume_trend_qc.py trend-result.json
    python examples/consume_trend_qc.py - < trend-result.json

The input is the JSON payload returned by the ChromaMCP MCP tool or by
``chromamcp.trend.evaluate_trend``.  This consumer only reads and re-packages
existing fields; it performs no statistical calculations and invents no
laboratory acceptance verdict.  Historical statistical control and method
acceptance stay separate domains.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SUPPORTED_SCHEMA_VERSIONS = frozenset({"1.0"})


def consume_trend_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Translate one ChromaMCP trend payload into neutral downstream findings."""
    version = payload.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"unsupported ChromaMCP trend schema_version {version!r}; "
            f"supported: {sorted(SUPPORTED_SCHEMA_VERSIONS)}"
        )
    trend = payload.get("trend")
    series_rows = payload.get("series")
    if not isinstance(trend, dict) or not isinstance(series_rows, list):
        raise ValueError("payload is missing trend or series fields")
    findings: list[dict[str, Any]] = []
    for series in series_rows:
        if not isinstance(series, dict):
            raise ValueError("each series entry must be an object")
        observations = series.get("observations")
        if not isinstance(observations, list):
            raise ValueError("series.observations must be a list")
        for observation in observations:
            if not isinstance(observation, dict):
                raise ValueError("each observation entry must be an object")
            domain_base = {
                "source_system": "chromamcp",
                "schema_version": version,
                "trend_id": trend.get("identifier"),
                "trend_sha256": trend.get("sha256"),
                "series_id": series.get("series_id"),
                "metric": series.get("metric"),
                "declared_unit": series.get("declared_unit"),
                "observation_id": observation.get("observation_id"),
                "acquisition_order": observation.get("order"),
                "conditions": observation.get("conditions"),
                "measurement": {
                    "status": observation.get("status"),
                    "value": observation.get("value"),
                    "unit": observation.get("unit"),
                    "formula_id": observation.get("formula_id"),
                    "reason": observation.get("reason"),
                },
            }
            rules = observation.get("rules")
            acceptance = observation.get("acceptance")
            if not isinstance(rules, list) or not isinstance(acceptance, dict):
                raise ValueError("observation is missing rules or acceptance")
            control_flags = [
                {
                    "rule_id": rule.get("rule_id"),
                    "reason": rule.get("reason"),
                    "inputs": rule.get("inputs"),
                    "parameters": rule.get("parameters"),
                    "source": rule.get("source"),
                    "provenance": rule.get("provenance"),
                }
                for rule in rules
                if isinstance(rule, dict) and rule.get("status") == "flag"
            ]
            control_not_evaluated = [
                {"rule_id": rule.get("rule_id"), "reason": rule.get("reason")}
                for rule in rules
                if isinstance(rule, dict) and rule.get("status") == "not-evaluated"
            ]
            findings.append(
                {
                    **domain_base,
                    "domain": "historical_statistical_control",
                    "status": observation.get("control_status"),
                    "flagged_rules": control_flags,
                    "not_evaluated_rules": control_not_evaluated,
                    "provenance": observation.get("provenance"),
                }
            )
            findings.append(
                {
                    **domain_base,
                    "domain": "method_acceptance",
                    "status": acceptance.get("verdict"),
                    "rule_id": acceptance.get("rule_id"),
                    "reason": acceptance.get("reason"),
                    "parameters": acceptance.get("parameters"),
                    "source": acceptance.get("source"),
                    "sequence_criteria": acceptance.get("sequence_criteria", []),
                    "provenance": observation.get("provenance"),
                }
            )
    return {
        "consumer": "chromamcp.examples.consume_trend_qc",
        "schema_version": version,
        "source": {
            "system": "chromamcp",
            "tool": "trend_qc",
            "trend_id": trend.get("identifier"),
            "trend_path": trend.get("path"),
            "trend_sha256": trend.get("sha256"),
            "reference_period": payload.get("reference_period"),
        },
        "decision_domains": [
            "historical_statistical_control",
            "method_acceptance",
        ],
        "independence_note": (
            "A result in one domain does not imply a result in the other; "
            "this consumer adds no combined pass/fail verdict."
        ),
        "findings": findings,
        "summary": payload.get("summary"),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print(
            "usage: consume_trend_qc.py <trend-result.json | ->",
            file=sys.stderr,
        )
        return 2
    source = args[0]
    try:
        text = (
            sys.stdin.read()
            if source == "-"
            else Path(source).read_text(encoding="utf-8")
        )
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError("top-level JSON payload must be an object")
        output = consume_trend_payload(payload)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"consume_trend_qc.py: {exc}", file=sys.stderr)
        return 1
    json.dump(output, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
