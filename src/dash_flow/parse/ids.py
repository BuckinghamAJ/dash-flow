"""Pure component ID canonicalization and prop-path / prop-assignment parsing."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import cast

from dash_flow.errors import ParseError

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
type JsonObj = dict[str, JsonValue]
type WildcardId = dict[str, JsonValue]
type ComponentIdLike = str | Mapping[str, JsonValue]

_MULTI_WRAP = ".."
_JSON_DECODER = json.JSONDecoder()


@dataclass(frozen=True, slots=True)
class PropChange:
    """One prop change: `id.prop = value`."""

    id: str
    prop: str
    value: JsonValue

    def __post_init__(self) -> None:
        cid = canonical_id(self.id)
        if cid != self.id:
            # Internal normalization on frozen PropChange so id is always canonical.
            object.__setattr__(self, "id", cid)

    @property
    def key(self) -> str:
        return f"{self.id}.{self.prop}"


def _dump_canonical(obj: Mapping[str, JsonValue]) -> str:
    return json.dumps(dict(obj), separators=(",", ":"), sort_keys=True)


@lru_cache(maxsize=1024)
def _parse_dict_str(raw: str) -> tuple[Mapping[str, JsonValue], str] | None:
    stripped = raw.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return MappingProxyType(parsed), _dump_canonical(parsed)


def dict_id_view(raw_id: ComponentIdLike) -> Mapping[str, JsonValue] | None:
    """Read-only view of a dict component ID or JSON object string, else None."""
    if not isinstance(raw_id, str):
        return raw_id
    cached = _parse_dict_str(raw_id)
    return cached[0] if cached is not None else None


def parse_dict_id(raw_id: ComponentIdLike) -> JsonObj | None:
    """Parse a dict component ID or JSON object string into a plain dict, else None."""
    view = dict_id_view(raw_id)
    return dict(view) if view is not None else None


def canonical_id(raw_id: ComponentIdLike) -> str:
    """Normalize a string or dict component ID into Dash's canonical string form."""
    if isinstance(raw_id, str):
        cached = _parse_dict_str(raw_id)
        return cached[1] if cached is not None else raw_id
    return _dump_canonical(raw_id)


def wire_id(raw_id: ComponentIdLike) -> str | JsonObj:
    """Return the wire representation of an ID (dict for dict IDs, str otherwise)."""
    parsed = parse_dict_id(raw_id)
    if parsed is not None:
        return parsed
    return cast("str", raw_id)


def _decode_dict_prefix(text: str) -> tuple[str, str]:
    try:
        obj, end = _JSON_DECODER.raw_decode(text)
    except json.JSONDecodeError as error:
        raise ParseError(f"invalid JSON component id in {text!r}: {error}") from error
    if not isinstance(obj, dict):
        raise ParseError(f"component id JSON must be an object in {text!r}")
    return canonical_id(obj), text[end:]


def split_prop_path(prop_path: str) -> tuple[str, str, tuple[str, ...]]:
    """Split `'id.prop[.nested...]'` or `'{"type":"x"}.prop[.nested...]'` cleanly."""
    if prop_path.startswith("{"):
        component_id, suffix = _decode_dict_prefix(prop_path)
        if not suffix.startswith("."):
            raise ParseError(f"expected '.prop' after JSON component id in {prop_path!r}")
        parts = suffix[1:].split(".")
        if not parts[0] or any(part == "" for part in parts):
            raise ParseError(f"prop path must be 'id.prop' or 'id.prop.path', got {prop_path!r}")
        return component_id, parts[0], tuple(parts[1:])

    parts = prop_path.split(".")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ParseError(f"prop path must be 'id.prop' or 'id.prop.path', got {prop_path!r}")
    return parts[0], parts[1], tuple(parts[2:])


def split_id_prop(prop_path: str) -> tuple[str, str]:
    """Split `'id.prop'` (including JSON dict IDs) into `(canonical_id, prop)`."""
    component_id, prop, rest = split_prop_path(prop_path)
    if rest:
        raise ParseError(f"expected 'id.prop' without nested path, got {prop_path!r}")
    return component_id, prop


def split_prop_assignment(assignment: str) -> tuple[str, str, str]:
    """Split `'id.prop=raw_value'` into `(canonical_id, prop, raw_value)`."""
    if assignment.startswith("{"):
        component_id, suffix = _decode_dict_prefix(assignment)
        key_tail, sep, raw = suffix.partition("=")
        if not sep or not key_tail.startswith("."):
            raise ParseError(f"assignment expects id.prop=value, got {assignment!r}")
        prop = key_tail[1:]
        if not prop or "." in prop:
            raise ParseError(f"assignment expects id.prop=value, got {assignment!r}")
        return component_id, prop, raw

    key, sep, raw = assignment.partition("=")
    if not sep:
        raise ParseError(f"assignment expects id.prop=value, got {assignment!r}")
    component_id, prop = split_id_prop(key)
    return component_id, prop, raw


def _split_multi_output_segments(inner: str) -> list[str]:
    segments: list[str] = []
    start = 0
    idx = 0
    length = len(inner)
    while idx < length:
        if inner[idx] == "{":
            try:
                _, idx = _JSON_DECODER.raw_decode(inner, idx)
                continue
            except json.JSONDecodeError:
                pass
        if inner.startswith("...", idx):
            segments.append(inner[start:idx])
            idx += 3
            start = idx
            continue
        idx += 1
    segments.append(inner[start:])
    return [seg for seg in segments if seg]


def _parse_single_output(segment: str) -> tuple[str, str]:
    if segment.startswith("{"):
        try:
            component_id, suffix = _decode_dict_prefix(segment)
        except ParseError:
            component_id, suffix = "", ""
        if suffix.startswith("."):
            clean_prop = suffix[1:].split("@", 1)[0] or "children"
            return component_id, clean_prop
    component_id, _, prop = segment.rpartition(".")
    clean_prop = (prop or "children").split("@", 1)[0]
    return component_id or segment, clean_prop


def split_output_string(output: str) -> tuple[tuple[str, str], ...]:
    """Parse single or `..a.x...b.y..` multi-output Dash output strings."""
    wrap_len = len(_MULTI_WRAP)
    if (
        output.startswith(_MULTI_WRAP)
        and output.endswith(_MULTI_WRAP)
        and len(output) > wrap_len * 2
    ):
        segments = _split_multi_output_segments(output[wrap_len:-wrap_len])
        return tuple(_parse_single_output(seg) for seg in segments)
    cleaned = output.strip(".")
    if not cleaned:
        return ()
    return (_parse_single_output(cleaned),)


def parse_prop_value(raw: str) -> JsonValue:
    """'3' -> 3, 'true' -> True, '[1,2]' -> [1, 2], else the raw string."""
    try:
        return cast("JsonValue", json.loads(raw))
    except (json.JSONDecodeError, TypeError):
        return raw


def parse_prop_assignments(assignments: Iterable[str]) -> tuple[PropChange, ...]:
    """['data-dropdown.value=margin'] -> (PropChange(data-dropdown, value, margin),)."""
    changes = []
    for assignment in assignments:
        component_id, prop, raw = split_prop_assignment(assignment)
        changes.append(PropChange(id=component_id, prop=prop, value=parse_prop_value(raw)))
    return tuple(changes)
