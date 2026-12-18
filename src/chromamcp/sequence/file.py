"""Strict sequence-definition file contract for bounded M3 evaluation.

The sequence file is YAML.  It contains only explicit identities, source
references, named peak windows and requested replicate statistics; it never
contains laboratory limits (those come from the separate criteria file) and no
missing identity is inferred.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from chromamcp import MAX_EXACT_ACQUISITION_ORDER
from chromamcp.errors import InaccessiblePathError, SequenceError

__all__ = [
    "REPLICATE_MEASUREMENTS",
    "Injection",
    "PeakWindow",
    "ReplicateStatisticRequest",
    "SequenceDefinition",
    "load_sequence",
    "parse_sequence",
]

REPLICATE_MEASUREMENTS = frozenset({"peak_area", "peak_height", "retention_time"})
_TOP_LEVEL_KEYS = frozenset(
    {"sequence", "method", "criteria", "injections", "replicate_statistics"}
)
_INJECTION_KEYS = frozenset(
    {
        "id",
        "order",
        "source",
        "chromatogram",
        "replicate_group",
        "roles",
        "void_time_min",
        "blank_window",
        "peak_windows",
    }
)
_PEAK_KEYS = frozenset({"left_index", "right_index", "required"})
_REPLICATE_KEYS = frozenset({"replicate_group", "peak", "measurements"})


@dataclass(frozen=True, slots=True)
class PeakWindow:
    """One explicit named peak window in one injection."""

    name: str
    left_index: int
    right_index: int
    required: bool = True


@dataclass(frozen=True, slots=True)
class Injection:
    """One acquisition in declared sequence order."""

    identity: str
    order: int
    source: str
    chromatogram: str
    replicate_group: str
    roles: tuple[str, ...]
    void_time_min: float | None
    blank_window: tuple[int, int] | None
    peak_windows: tuple[PeakWindow, ...]

    def peak(self, name: str) -> PeakWindow | None:
        for window in self.peak_windows:
            if window.name == name:
                return window
        return None


@dataclass(frozen=True, slots=True)
class ReplicateStatisticRequest:
    """Explicit request for replicate statistics on one named peak."""

    replicate_group: str
    peak: str
    measurements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SequenceDefinition:
    """Parsed and structurally checked sequence definition."""

    identifier: str
    method: str
    criteria_identifier: str
    injections: tuple[Injection, ...]
    replicate_statistics: tuple[ReplicateStatisticRequest, ...]


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that refuses duplicate mapping keys."""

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
                raise SequenceError(
                    "sequence mapping keys must be scalar values."
                ) from exc
            if duplicate:
                raise SequenceError(
                    f"duplicate sequence mapping key {key!r} at line "
                    f"{key_node.start_mark.line + 1}; state each key once."
                )
        return super().construct_mapping(node, deep=deep)


def load_sequence(path: str | Path) -> SequenceDefinition:
    """Read and parse a sequence definition file as UTF-8 YAML."""
    resolved = Path(path)
    if not resolved.exists():
        raise InaccessiblePathError(f"No such sequence file: '{resolved}'.")
    if not resolved.is_file():
        raise InaccessiblePathError(f"Not a regular file: '{resolved}'.")
    try:
        text = resolved.read_text(encoding="utf-8")
    except OSError as exc:
        raise InaccessiblePathError(f"Could not read '{resolved}': {exc}") from exc
    return parse_sequence(text)


def parse_sequence(text: str) -> SequenceDefinition:
    """Parse strict sequence YAML, refusing unknown/duplicate/ambiguous shapes."""
    try:
        raw = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise SequenceError(f"the sequence file is not valid YAML: {exc}") from exc
    except SequenceError:
        raise
    if not isinstance(raw, Mapping):
        raise SequenceError(
            "the sequence file must be a YAML mapping at the top level."
        )
    _reject_unknown(raw, _TOP_LEVEL_KEYS, "the sequence file")
    injections = _injections(raw.get("injections"))
    replicate_statistics = _replicate_requests(
        raw.get("replicate_statistics"), injections
    )
    return SequenceDefinition(
        identifier=_non_empty_text(raw, "sequence"),
        method=_non_empty_text(raw, "method"),
        criteria_identifier=_non_empty_text(raw, "criteria"),
        injections=injections,
        replicate_statistics=replicate_statistics,
    )


def _reject_unknown(
    mapping: Mapping[object, object], allowed: frozenset[str], where: str
) -> None:
    boolean_keys = sorted(str(key) for key in mapping if isinstance(key, bool))
    if boolean_keys:
        raise SequenceError(
            f"{where} has a YAML boolean key ({boolean_keys}); quote the key."
        )
    unknown = sorted(str(key) for key in set(mapping) - allowed)
    if unknown:
        raise SequenceError(
            f"{where} has unknown key(s) {unknown}; allowed keys are {sorted(allowed)}."
        )


def _non_empty_text(mapping: Mapping[object, object], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SequenceError(f"'{key}' must be a non-empty string.")
    return value


def _text(mapping: Mapping[object, object], key: str, where: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SequenceError(f"{where}: '{key}' must be a non-empty string.")
    return value


def _injections(value: object) -> tuple[Injection, ...]:
    if not isinstance(value, list) or not value:
        raise SequenceError("'injections' must be a non-empty list.")
    injections: list[Injection] = []
    identities: set[str] = set()
    orders: set[int] = set()
    for index, item in enumerate(value):
        where = f"injections[{index}]"
        if not isinstance(item, Mapping):
            raise SequenceError(f"{where} must be a mapping.")
        _reject_unknown(item, _INJECTION_KEYS, where)
        identity = _text(item, "id", where)
        if identity in identities:
            raise SequenceError(f"{where}: duplicate injection id {identity!r}.")
        identities.add(identity)
        order = item.get("order")
        if (
            isinstance(order, bool)
            or not isinstance(order, int)
            or order < 0
            or order > MAX_EXACT_ACQUISITION_ORDER
        ):
            raise SequenceError(
                f"{where}: 'order' must be an integer in "
                f"0..{MAX_EXACT_ACQUISITION_ORDER}; got {order!r}."
            )
        if order in orders:
            raise SequenceError(
                f"{where}: duplicate acquisition order {order}; order must be unique."
            )
        orders.add(order)
        roles = _roles(item.get("roles"), where)
        void_time = item.get("void_time_min")
        if void_time is not None:
            if isinstance(void_time, bool) or not isinstance(void_time, (int, float)):
                raise SequenceError(
                    f"{where}: 'void_time_min' must be a positive finite number."
                )
            try:
                void_time = float(void_time)
            except OverflowError as exc:
                raise SequenceError(
                    f"{where}: 'void_time_min' must be a positive finite number."
                ) from exc
            if not math.isfinite(void_time) or void_time <= 0.0:
                raise SequenceError(
                    f"{where}: 'void_time_min' must be a positive finite number."
                )
        blank_window = _blank_window(item.get("blank_window"), where)
        peak_windows = _peak_windows(item.get("peak_windows"), where)
        injections.append(
            Injection(
                identity=identity,
                order=order,
                source=_text(item, "source", where),
                chromatogram=_text(item, "chromatogram", where),
                replicate_group=_text(item, "replicate_group", where),
                roles=roles,
                void_time_min=void_time,
                blank_window=blank_window,
                peak_windows=peak_windows,
            )
        )
    # Return in explicit acquisition order; order is unique and checked.
    return tuple(sorted(injections, key=lambda injection: injection.order))


def _roles(value: object, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise SequenceError(f"{where}: 'roles' must be a list of non-empty labels.")
    return tuple(value)


def _blank_window(value: object, where: str) -> tuple[int, int] | None:
    if value is None:
        return None
    if isinstance(value, list):
        if len(value) != 2 or any(
            isinstance(item, bool) or not isinstance(item, int) for item in value
        ):
            raise SequenceError(
                f"{where}: 'blank_window' must be [left_index, right_index] or "
                "a mapping with left_index/right_index."
            )
        left, right = int(value[0]), int(value[1])
    elif isinstance(value, Mapping):
        _reject_unknown(
            value, frozenset({"left_index", "right_index"}), f"{where}.blank_window"
        )
        raw_left = value.get("left_index")
        raw_right = value.get("right_index")
        if isinstance(raw_left, bool) or not isinstance(raw_left, int):
            raise SequenceError(f"{where}: blank_window left_index must be an integer.")
        if isinstance(raw_right, bool) or not isinstance(raw_right, int):
            raise SequenceError(
                f"{where}: blank_window right_index must be an integer."
            )
        left, right = raw_left, raw_right
    else:
        raise SequenceError(
            f"{where}: 'blank_window' must be [left_index, right_index] or a mapping."
        )
    if left < 0 or right <= left:
        raise SequenceError(
            f"{where}: blank_window must satisfy 0 <= left_index < right_index; "
            f"got [{left}, {right}]."
        )
    return left, right


def _peak_windows(value: object, where: str) -> tuple[PeakWindow, ...]:
    if not isinstance(value, Mapping) or not value:
        raise SequenceError(f"{where}: 'peak_windows' must be a non-empty mapping.")
    windows: list[PeakWindow] = []
    for raw_name, raw_window in value.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise SequenceError(f"{where}: peak names must be non-empty strings.")
        window_where = f"{where}.peak_windows[{raw_name!r}]"
        if isinstance(raw_window, list):
            if len(raw_window) != 2 or any(
                isinstance(item, bool) or not isinstance(item, int)
                for item in raw_window
            ):
                raise SequenceError(
                    f"{window_where}: window must be [left_index, right_index] "
                    "or a mapping with left_index/right_index/required."
                )
            left, right = int(raw_window[0]), int(raw_window[1])
            required = True
        elif isinstance(raw_window, Mapping):
            _reject_unknown(raw_window, _PEAK_KEYS, window_where)
            raw_left = raw_window.get("left_index")
            raw_right = raw_window.get("right_index")
            if isinstance(raw_left, bool) or not isinstance(raw_left, int):
                raise SequenceError(f"{window_where}: 'left_index' must be an integer.")
            if isinstance(raw_right, bool) or not isinstance(raw_right, int):
                raise SequenceError(
                    f"{window_where}: 'right_index' must be an integer."
                )
            left, right = raw_left, raw_right
            required = raw_window.get("required", True)
            if not isinstance(required, bool):
                raise SequenceError(f"{window_where}: 'required' must be a boolean.")
        else:
            raise SequenceError(
                f"{window_where}: window must be [left_index, right_index] or "
                "a mapping with left_index/right_index/required."
            )
        if left < 0 or right <= left:
            raise SequenceError(
                f"{window_where}: window must satisfy 0 <= left_index < "
                f"right_index; got [{left}, {right}]."
            )
        windows.append(
            PeakWindow(
                name=raw_name,
                left_index=int(left),
                right_index=int(right),
                required=required,
            )
        )
    return tuple(windows)


def _replicate_requests(
    value: object, injections: tuple[Injection, ...]
) -> tuple[ReplicateStatisticRequest, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise SequenceError("'replicate_statistics' must be a list when present.")
    groups = {injection.replicate_group for injection in injections}
    requests: list[ReplicateStatisticRequest] = []
    requested_keys: set[tuple[str, str, str]] = set()
    for index, item in enumerate(value):
        where = f"replicate_statistics[{index}]"
        if not isinstance(item, Mapping):
            raise SequenceError(f"{where} must be a mapping.")
        _reject_unknown(item, _REPLICATE_KEYS, where)
        group = _text(item, "replicate_group", where)
        if group not in groups:
            raise SequenceError(
                f"{where}: replicate_group {group!r} is not declared by any injection."
            )
        peak = _text(item, "peak", where)
        measurements = item.get("measurements")
        if not isinstance(measurements, list) or not measurements:
            raise SequenceError(
                f"{where}: 'measurements' must be a non-empty list of "
                f"{sorted(REPLICATE_MEASUREMENTS)}."
            )
        parsed: list[str] = []
        for measurement in measurements:
            if (
                not isinstance(measurement, str)
                or measurement not in REPLICATE_MEASUREMENTS
            ):
                raise SequenceError(
                    f"{where}: unknown replicate measurement {measurement!r}; "
                    f"allowed are {sorted(REPLICATE_MEASUREMENTS)}."
                )
            key = (group, peak, measurement)
            if key in requested_keys:
                raise SequenceError(
                    f"{where}: duplicate replicate statistic request {key!r}."
                )
            requested_keys.add(key)
            parsed.append(measurement)
        requests.append(
            ReplicateStatisticRequest(
                replicate_group=group,
                peak=peak,
                measurements=tuple(parsed),
            )
        )
    return tuple(requests)
