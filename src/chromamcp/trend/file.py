"""Strict longitudinal QC definition contract for bounded M3 trend analysis."""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from chromamcp import MAX_EXACT_ACQUISITION_ORDER
from chromamcp.errors import InaccessiblePathError, TrendError
from chromamcp.sequence.file import REPLICATE_MEASUREMENTS

__all__ = [
    "TREND_METRICS",
    "Condition",
    "ObservationDefinition",
    "SeriesDefinition",
    "TrendDefinition",
    "load_trend",
    "parse_trend",
]

TREND_METRICS = frozenset(
    {
        "retention_time",
        "peak_area",
        "peak_height",
        "plate_number",
        "resolution",
        "symmetry_factor",
        "signal_to_noise",
        "rsd_replicates",
    }
)
_SINGLE_PEAK_METRICS = frozenset(
    {
        "retention_time",
        "peak_area",
        "peak_height",
        "plate_number",
        "symmetry_factor",
        "signal_to_noise",
    }
)
_TOP_KEYS = frozenset({"trend", "series", "observations", "reference_period"})
_SERIES_KEYS = frozenset(
    {
        "id",
        "metric",
        "peak",
        "between",
        "injection",
        "replicate_group",
        "measurement",
        "unit",
        "limits",
        "drift_limit",
    }
)
_OBS_KEYS = frozenset({"id", "order", "sequence", "criteria", "conditions"})
_CONDITION_KEYS = frozenset({"instrument", "column", "method"})
_REFERENCE_KEYS = frozenset({"observation_ids"})
_LIMIT_KEYS = frozenset({"lower", "upper"})


@dataclass(frozen=True, slots=True)
class SeriesDefinition:
    """One monitored longitudinal series selector and its explicit rules."""

    identifier: str
    metric: str
    peak: str | None = None
    between: tuple[str, str] | None = None
    injection: str | None = None
    replicate_group: str | None = None
    measurement: str | None = None
    unit: str | None = None
    lower_limit: float | None = None
    upper_limit: float | None = None
    drift_limit: float | None = None


@dataclass(frozen=True, slots=True)
class Condition:
    """Explicit acquisition/method condition labels used to detect changes."""

    instrument: str
    column: str
    method: str

    def as_dict(self) -> dict[str, str]:
        return {
            "instrument": self.instrument,
            "column": self.column,
            "method": self.method,
        }


@dataclass(frozen=True, slots=True)
class ObservationDefinition:
    """One chronological sequence assessment observation."""

    identifier: str
    order: int
    sequence: str
    criteria: str
    conditions: Condition


@dataclass(frozen=True, slots=True)
class TrendDefinition:
    """Parsed and checked trend definition."""

    identifier: str
    series: tuple[SeriesDefinition, ...]
    observations: tuple[ObservationDefinition, ...]
    reference_observation_ids: tuple[str, ...]

    def observation(self, identifier: str) -> ObservationDefinition | None:
        for item in self.observations:
            if item.identifier == identifier:
                return item
        return None


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(
        self, node: yaml.nodes.MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        self.flatten_mapping(node)
        keys: set[object] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in keys
                keys.add(key)
            except TypeError as exc:
                raise TrendError("trend mapping keys must be scalar values.") from exc
            if duplicate:
                raise TrendError(
                    f"duplicate trend mapping key {key!r} at line "
                    f"{key_node.start_mark.line + 1}; state each key once."
                )
        return super().construct_mapping(node, deep=deep)


def load_trend(path: str | Path) -> TrendDefinition:
    resolved = Path(path)
    if not resolved.exists():
        raise InaccessiblePathError(f"No such trend file: '{resolved}'.")
    if not resolved.is_file():
        raise InaccessiblePathError(f"Not a regular file: '{resolved}'.")
    try:
        text = resolved.read_text(encoding="utf-8")
    except OSError as exc:
        raise InaccessiblePathError(f"Could not read '{resolved}': {exc}") from exc
    return parse_trend(text)


def parse_trend(text: str) -> TrendDefinition:
    try:
        raw = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise TrendError(f"the trend file is not valid YAML: {exc}") from exc
    except TrendError:
        raise
    if not isinstance(raw, Mapping):
        raise TrendError("the trend file must be a YAML mapping at the top level.")
    _reject_unknown(raw, _TOP_KEYS, "the trend file")
    identifier = _text(raw, "trend", "the trend file")
    series = _series(raw.get("series"))
    observations = _observations(raw.get("observations"))
    reference_ids = _reference_ids(raw.get("reference_period"), observations)
    return TrendDefinition(
        identifier=identifier,
        series=series,
        observations=observations,
        reference_observation_ids=reference_ids,
    )


def _reject_unknown(
    mapping: Mapping[object, object], allowed: frozenset[str], where: str
) -> None:
    boolean_keys = sorted(str(key) for key in mapping if isinstance(key, bool))
    if boolean_keys:
        raise TrendError(f"{where} has a YAML boolean key ({boolean_keys}); quote it.")
    unknown = sorted(str(key) for key in set(mapping) - allowed)
    if unknown:
        raise TrendError(
            f"{where} has unknown key(s) {unknown}; allowed keys are {sorted(allowed)}."
        )


def _text(mapping: Mapping[object, object], key: str, where: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise TrendError(f"{where}: '{key}' must be a non-empty string.")
    return value


def _optional_text(
    mapping: Mapping[object, object], key: str, where: str
) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise TrendError(f"{where}: '{key}' must be a non-empty string.")
    return value


def _series(value: object) -> tuple[SeriesDefinition, ...]:
    if not isinstance(value, list) or not value:
        raise TrendError("'series' must be a non-empty list.")
    result: list[SeriesDefinition] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        where = f"series[{index}]"
        if not isinstance(item, Mapping):
            raise TrendError(f"{where} must be a mapping.")
        _reject_unknown(item, _SERIES_KEYS, where)
        identifier = _text(item, "id", where)
        if identifier in seen:
            raise TrendError(f"{where}: duplicate series id {identifier!r}.")
        seen.add(identifier)
        metric = _text(item, "metric", where)
        if metric not in TREND_METRICS:
            raise TrendError(
                f"{where}: metric must be one of {sorted(TREND_METRICS)}; got {metric!r}."
            )
        peak = _optional_text(item, "peak", where)
        injection = _optional_text(item, "injection", where)
        replicate_group = _optional_text(item, "replicate_group", where)
        measurement = _optional_text(item, "measurement", where)
        unit = _optional_text(item, "unit", where)
        between: tuple[str, str] | None = None
        if metric == "resolution":
            raw_between = item.get("between")
            if (
                not isinstance(raw_between, list)
                or len(raw_between) != 2
                or not all(isinstance(x, str) and x.strip() for x in raw_between)
                or raw_between[0] == raw_between[1]
            ):
                raise TrendError(
                    f"{where}: resolution needs 'between' as two distinct non-empty peak names."
                )
            between = (raw_between[0], raw_between[1])
            for key in ("peak", "replicate_group", "measurement"):
                if item.get(key) is not None:
                    raise TrendError(f"{where}: '{key}' is not allowed for resolution.")
        elif metric == "rsd_replicates":
            if peak is None or replicate_group is None or measurement is None:
                raise TrendError(
                    f"{where}: rsd_replicates needs 'peak', 'replicate_group' "
                    "and 'measurement'."
                )
            if measurement not in REPLICATE_MEASUREMENTS:
                raise TrendError(
                    f"{where}: measurement must be one of "
                    f"{sorted(REPLICATE_MEASUREMENTS)}; got {measurement!r}."
                )
            for key in ("between", "injection"):
                if item.get(key) is not None:
                    raise TrendError(
                        f"{where}: '{key}' is not allowed for rsd_replicates."
                    )
        else:
            assert metric in _SINGLE_PEAK_METRICS
            if peak is None:
                raise TrendError(f"{where}: '{metric}' needs 'peak'.")
            for key in ("between", "replicate_group", "measurement"):
                if item.get(key) is not None:
                    raise TrendError(f"{where}: '{key}' is not allowed for {metric}.")
        lower, upper = _limits(item.get("limits"), where)
        drift_limit = item.get("drift_limit")
        if drift_limit is not None:
            if isinstance(drift_limit, bool) or not isinstance(
                drift_limit, (int, float)
            ):
                raise TrendError(
                    f"{where}: 'drift_limit' must be a non-negative finite number."
                )
            try:
                drift_limit = float(drift_limit)
            except OverflowError as exc:
                raise TrendError(
                    f"{where}: 'drift_limit' must be a non-negative finite number."
                ) from exc
            if not math.isfinite(drift_limit) or drift_limit < 0.0:
                raise TrendError(
                    f"{where}: 'drift_limit' must be a non-negative finite number."
                )
        result.append(
            SeriesDefinition(
                identifier=identifier,
                metric=metric,
                peak=peak,
                between=between,
                injection=injection,
                replicate_group=replicate_group,
                measurement=measurement,
                unit=unit,
                lower_limit=lower,
                upper_limit=upper,
                drift_limit=drift_limit,
            )
        )
    return tuple(result)


def _limits(value: object, where: str) -> tuple[float | None, float | None]:
    if value is None:
        return None, None
    if not isinstance(value, Mapping):
        raise TrendError(f"{where}: 'limits' must be a mapping with lower/upper.")
    _reject_unknown(value, _LIMIT_KEYS, f"{where}.limits")
    lower_raw = value.get("lower")
    upper_raw = value.get("upper")
    if lower_raw is None and upper_raw is None:
        raise TrendError(f"{where}: 'limits' needs at least one of lower or upper.")
    parsed: list[float | None] = []
    for label, raw in (("lower", lower_raw), ("upper", upper_raw)):
        if raw is None:
            parsed.append(None)
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise TrendError(f"{where}: limits.{label} must be a finite number.")
        try:
            number = float(raw)
        except OverflowError as exc:
            raise TrendError(
                f"{where}: limits.{label} must be a finite number."
            ) from exc
        if not math.isfinite(number):
            raise TrendError(f"{where}: limits.{label} must be a finite number.")
        parsed.append(number)
    lower, upper = parsed
    if lower is not None and upper is not None and lower > upper:
        raise TrendError(f"{where}: limits.lower cannot exceed limits.upper.")
    return lower, upper


def _conditions(value: object, where: str) -> Condition:
    if not isinstance(value, Mapping):
        raise TrendError(f"{where}: 'conditions' must be a mapping.")
    _reject_unknown(value, _CONDITION_KEYS, f"{where}.conditions")
    return Condition(
        instrument=_text(value, "instrument", f"{where}.conditions"),
        column=_text(value, "column", f"{where}.conditions"),
        method=_text(value, "method", f"{where}.conditions"),
    )


def _observations(value: object) -> tuple[ObservationDefinition, ...]:
    if not isinstance(value, list) or not value:
        raise TrendError("'observations' must be a non-empty list.")
    result: list[ObservationDefinition] = []
    identities: set[str] = set()
    orders: set[int] = set()
    for index, item in enumerate(value):
        where = f"observations[{index}]"
        if not isinstance(item, Mapping):
            raise TrendError(f"{where} must be a mapping.")
        _reject_unknown(item, _OBS_KEYS, where)
        identity = _text(item, "id", where)
        if identity in identities:
            raise TrendError(f"{where}: duplicate observation id {identity!r}.")
        identities.add(identity)
        order = item.get("order")
        if (
            isinstance(order, bool)
            or not isinstance(order, int)
            or order < 0
            or order > MAX_EXACT_ACQUISITION_ORDER
        ):
            raise TrendError(
                f"{where}: 'order' must be an integer in "
                f"0..{MAX_EXACT_ACQUISITION_ORDER}; got {order!r}."
            )
        if order in orders:
            raise TrendError(
                f"{where}: duplicate observation order {order}; order must be unique."
            )
        orders.add(order)
        result.append(
            ObservationDefinition(
                identifier=identity,
                order=order,
                sequence=_text(item, "sequence", where),
                criteria=_text(item, "criteria", where),
                conditions=_conditions(item.get("conditions"), where),
            )
        )
    return tuple(sorted(result, key=lambda item: item.order))


def _reference_ids(
    value: object, observations: tuple[ObservationDefinition, ...]
) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        raise TrendError("'reference_period' must be a mapping with observation_ids.")
    _reject_unknown(value, _REFERENCE_KEYS, "reference_period")
    raw_ids = value.get("observation_ids")
    if (
        not isinstance(raw_ids, list)
        or not raw_ids
        or not all(isinstance(item, str) and item.strip() for item in raw_ids)
    ):
        raise TrendError(
            "reference_period.observation_ids must be a non-empty list of ids."
        )
    if len(set(raw_ids)) != len(raw_ids):
        raise TrendError("reference_period.observation_ids must not repeat an id.")
    by_id = {item.identifier: item for item in observations}
    missing = [item for item in raw_ids if item not in by_id]
    if missing:
        raise TrendError(
            f"reference_period refers to unknown observation id(s) {missing}."
        )
    reference_orders = [by_id[item].order for item in raw_ids]
    non_reference_orders = [
        item.order for item in observations if item.identifier not in set(raw_ids)
    ]
    if non_reference_orders and max(reference_orders) >= min(non_reference_orders):
        raise TrendError(
            "reference_period observations must precede monitored observations; "
            "future observations cannot define the historical baseline."
        )
    return tuple(
        item.identifier
        for item in sorted(
            (by_id[item] for item in raw_ids), key=lambda item: item.order
        )
    )
