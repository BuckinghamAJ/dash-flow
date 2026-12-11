"""Pure pattern-matching helpers for Dash wildcard IDs (`MATCH`, `ALL`, `ALLSMALLER`).

Dash serializes dictionary component IDs into compact, key-sorted JSON strings
on the wire (`{"index":0,"type":"filter"}`). This module canonicalizes dict IDs,
parses dot-separated targets and multi-output strings without breaking on JSON
dots or braces, and resolves `MATCH` / `ALL` / `ALLSMALLER` bindings against
currently mounted component IDs.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from itertools import chain
from typing import Literal, cast

from dash_flow.errors import ParseError

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
type JsonObj = dict[str, JsonValue]
type WildcardId = dict[str, JsonValue]
type ComponentIdLike = str | Mapping[str, JsonValue]
type WildcardKind = Literal["MATCH", "ALL", "ALLSMALLER"]
type ConcreteBinding = tuple[tuple[str, JsonValue], ...]

WILDCARD_MATCH: WildcardKind = "MATCH"
WILDCARD_ALL: WildcardKind = "ALL"
WILDCARD_ALLSMALLER: WildcardKind = "ALLSMALLER"
WILDCARD_ANY: frozenset[WildcardKind] = frozenset(
    {WILDCARD_MATCH, WILDCARD_ALL, WILDCARD_ALLSMALLER}
)
WILDCARD_MATCH_ONLY: frozenset[WildcardKind] = frozenset({WILDCARD_MATCH})
WILDCARD_MULTI: frozenset[WildcardKind] = frozenset({WILDCARD_ALL, WILDCARD_ALLSMALLER})
WILDCARD_ALLSMALLER_ONLY: frozenset[WildcardKind] = frozenset({WILDCARD_ALLSMALLER})
_WILDCARD_MAP: dict[str, WildcardKind] = {
    WILDCARD_MATCH: WILDCARD_MATCH,
    WILDCARD_ALL: WILDCARD_ALL,
    WILDCARD_ALLSMALLER: WILDCARD_ALLSMALLER,
}
_MULTI_WRAP = ".."
_JSON_DECODER = json.JSONDecoder()


def wildcard_kind(value: object) -> WildcardKind | None:
    """Return `'MATCH'`, `'ALL'`, or `'ALLSMALLER'` for a serialized Dash wildcard."""
    if isinstance(value, (list, tuple)) and len(value) == 1:
        item = value[0]
        if isinstance(item, str):
            return _WILDCARD_MAP.get(item)
    return None


@lru_cache(maxsize=1024)
def _parse_json_dict_str(raw: str) -> tuple[tuple[str, JsonValue], ...] | None:
    stripped = raw.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return tuple(parsed.items())


def parse_dict_id(raw_id: ComponentIdLike) -> JsonObj | None:
    """Parse a dict component ID or JSON object string into a plain dict, else None."""
    if isinstance(raw_id, Mapping):
        return dict(raw_id)
    cached = _parse_json_dict_str(raw_id)
    return dict(cached) if cached is not None else None


@lru_cache(maxsize=1024)
def _canonical_str(raw_id: str) -> str:
    cached = _parse_json_dict_str(raw_id)
    if cached is not None:
        return json.dumps(dict(cached), separators=(",", ":"), sort_keys=True)
    return raw_id


def canonical_id(raw_id: ComponentIdLike) -> str:
    """Normalize a string or dict component ID into Dash's canonical string form."""
    if isinstance(raw_id, str):
        return _canonical_str(raw_id)
    return json.dumps(dict(raw_id), separators=(",", ":"), sort_keys=True)


def wire_id(raw_id: ComponentIdLike) -> str | JsonObj:
    """Return the wire representation of an ID (dict for dict IDs, str otherwise)."""
    parsed = parse_dict_id(raw_id)
    if parsed is not None:
        return parsed
    return cast("str", raw_id)


def has_wildcard(raw_id: ComponentIdLike, kinds: frozenset[WildcardKind] = WILDCARD_ANY) -> bool:
    """Whether `raw_id` is a dict ID containing any wildcard in `kinds`."""
    parsed = parse_dict_id(raw_id)
    if parsed is None:
        return False
    return any(wildcard_kind(val) in kinds for val in parsed.values())


def _decode_dict_prefix_or_raise(text: str, full_input: str) -> tuple[str, str]:
    try:
        obj, end = _JSON_DECODER.raw_decode(text)
    except json.JSONDecodeError as error:
        raise ParseError(f"invalid JSON component id in {full_input!r}: {error}") from error
    if not isinstance(obj, dict):
        raise ParseError(f"component id JSON must be an object in {full_input!r}")
    return canonical_id(obj), text[end:]


def _try_decode_dict_prefix(text: str) -> tuple[str, str] | None:
    if not text.startswith("{"):
        return None
    try:
        obj, end = _JSON_DECODER.raw_decode(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    return canonical_id(obj), text[end:]


def split_target(target: str) -> tuple[str, str, tuple[str, ...]]:
    """Split `'id.prop[.nested...]'` or `'{"type":"x"}.prop[.nested...]'` cleanly."""
    if target.startswith("{"):
        id_, suffix = _decode_dict_prefix_or_raise(target, target)
        if not suffix.startswith("."):
            raise ParseError(f"expected '.prop' after JSON component id in {target!r}")
        parts = suffix[1:].split(".")
        if not parts or not parts[0] or any(part == "" for part in parts):
            raise ParseError(f"target must be 'id.prop' or 'id.prop.path', got {target!r}")
        return id_, parts[0], tuple(parts[1:])

    parts = target.split(".")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ParseError(f"target must be 'id.prop' or 'id.prop.path', got {target!r}")
    return parts[0], parts[1], tuple(parts[2:])


def split_id_prop(target: str) -> tuple[str, str]:
    """Split `'id.prop'` (including JSON dict IDs) into `(canonical_id, prop)`."""
    id_, prop, rest = split_target(target)
    if rest:
        raise ParseError(f"expected 'id.prop' without nested path, got {target!r}")
    return id_, prop


def split_set_spec(spec: str) -> tuple[str, str, str]:
    """Split `'id.prop=raw_value'` into `(canonical_id, prop, raw_value)`."""
    if spec.startswith("{"):
        id_, suffix = _decode_dict_prefix_or_raise(spec, spec)
        key_tail, sep, raw = suffix.partition("=")
        if not sep or not key_tail.startswith("."):
            raise ParseError(f"set expects id.prop=value, got {spec!r}")
        prop = key_tail[1:]
        if not prop or "." in prop:
            raise ParseError(f"set expects id.prop=value, got {spec!r}")
        return id_, prop, raw

    key, sep, raw = spec.partition("=")
    if not sep:
        raise ParseError(f"set expects id.prop=value, got {spec!r}")
    id_, prop = split_id_prop(key)
    return id_, prop, raw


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
    if (decoded := _try_decode_dict_prefix(segment)) is not None:
        id_, suffix = decoded
        if suffix.startswith("."):
            clean_prop = suffix[1:].split("@", 1)[0] or "children"
            return id_, clean_prop
    id_, _, prop = segment.rpartition(".")
    clean_prop = (prop or "children").split("@", 1)[0]
    return id_ or segment, clean_prop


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


def _values_equal(left: object, right: object) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return (type(left) is bool) is (type(right) is bool) and left == right
    return type(left) is type(right) and left == right


def _is_smaller(candidate: object, target: object) -> bool:
    if isinstance(candidate, bool) or isinstance(target, bool):
        return False
    if isinstance(candidate, (int, float)) and isinstance(target, (int, float)):
        return candidate < target
    if isinstance(candidate, str) and isinstance(target, str):
        return candidate < target
    return False


def matches_template(
    template_id: ComponentIdLike,
    concrete_id: str,
    binding: Mapping[str, JsonValue] | None = None,
) -> bool:
    """Whether `concrete_id` matches `template_id` under an optional `MATCH` binding."""
    t_dict = parse_dict_id(template_id)
    if t_dict is None:
        return canonical_id(template_id) == canonical_id(concrete_id)
    c_dict = parse_dict_id(concrete_id)
    if c_dict is None or t_dict.keys() != c_dict.keys():
        return False
    active = binding or {}
    return all(_key_matches(key, t_val, c_dict[key], active) for key, t_val in t_dict.items())


def _key_matches(
    key: str,
    template_val: JsonValue,
    concrete_val: JsonValue,
    binding: Mapping[str, JsonValue],
) -> bool:
    kind = wildcard_kind(template_val)
    if kind is None:
        return _values_equal(template_val, concrete_val)
    if kind == WILDCARD_MATCH:
        return key not in binding or _values_equal(concrete_val, binding[key])
    if kind == WILDCARD_ALLSMALLER:
        return key in binding and _is_smaller(concrete_val, binding[key])
    return True


def matches_trigger_template(template_id: ComponentIdLike, concrete_id: str) -> bool:
    """Whether `concrete_id` can trigger `template_id` (fixed keys match, same keys)."""
    t_dict = parse_dict_id(template_id)
    if t_dict is None:
        return canonical_id(template_id) == canonical_id(concrete_id)
    c_dict = parse_dict_id(concrete_id)
    if c_dict is None or t_dict.keys() != c_dict.keys():
        return False
    return all(
        wildcard_kind(t_val) is not None or _values_equal(t_val, c_dict[key])
        for key, t_val in t_dict.items()
    )


def extract_match_binding(template_id: ComponentIdLike, concrete_id: str) -> ConcreteBinding | None:
    """Extract sorted `(key, value)` pairs for `MATCH` wildcards, or None on mismatch."""
    t_dict = parse_dict_id(template_id)
    if t_dict is None:
        return () if canonical_id(template_id) == canonical_id(concrete_id) else None
    c_dict = parse_dict_id(concrete_id)
    if c_dict is None or t_dict.keys() != c_dict.keys():
        return None
    pairs: list[tuple[str, JsonValue]] = []
    for key in sorted(t_dict):
        t_val = t_dict[key]
        kind = wildcard_kind(t_val)
        if kind is None:
            if not _values_equal(t_val, c_dict[key]):
                return None
        elif kind == WILDCARD_MATCH:
            pairs.append((key, c_dict[key]))
    return tuple(pairs)


def extract_allsmaller_values(template_id: ComponentIdLike, concrete_id: str) -> JsonObj:
    """Return `{key: concrete_val}` for every `ALLSMALLER` key on a matched template."""
    t_dict = parse_dict_id(template_id)
    c_dict = parse_dict_id(concrete_id)
    if t_dict is None or c_dict is None:
        return {}
    return {
        key: c_dict[key]
        for key, t_val in t_dict.items()
        if wildcard_kind(t_val) == WILDCARD_ALLSMALLER and key in c_dict
    }


def match_mounted(
    template_id: ComponentIdLike,
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue] | None = None,
) -> tuple[str, ...]:
    """Return canonical IDs from `mounted_ids` matching `template_id` in layout order."""
    return tuple(cid for cid in mounted_ids if matches_template(template_id, cid, binding))


def _dedupe_bindings(bindings: Iterable[ConcreteBinding]) -> tuple[ConcreteBinding, ...]:
    seen: set[str] = set()
    ordered: list[ConcreteBinding] = []
    for binding in bindings:
        normalized = tuple(sorted(binding))
        marker = json.dumps(normalized, separators=(",", ":"))
        if marker not in seen:
            seen.add(marker)
            ordered.append(normalized)
    return tuple(ordered)


def _merge_binding(left: ConcreteBinding, right: ConcreteBinding) -> ConcreteBinding | None:
    merged = dict(left)
    for key, val in right:
        if key in merged and not _values_equal(merged[key], val):
            return None
        merged[key] = val
    return tuple(sorted(merged.items()))


def _bindings_for_template(
    template_id: ComponentIdLike, mounted_ids: Sequence[str]
) -> tuple[ConcreteBinding, ...]:
    extracted = (
        binding
        for cid in mounted_ids
        if (binding := extract_match_binding(template_id, cid)) is not None
    )
    return _dedupe_bindings(extracted)


def enumerate_match_bindings(
    template_ids: Iterable[ComponentIdLike], mounted_ids: Sequence[str]
) -> tuple[ConcreteBinding, ...]:
    """Enumerate all concrete `MATCH` bindings observable across `mounted_ids`."""
    match_templates = [tpl for tpl in template_ids if has_wildcard(tpl, WILDCARD_MATCH_ONLY)]
    if not match_templates:
        return ((),)

    groups = [_bindings_for_template(tpl, mounted_ids) for tpl in match_templates]
    key_sets = [{key for key, _ in grp[0]} for grp in groups if grp]
    if len(key_sets) <= 1 or all(ks == key_sets[0] for ks in key_sets):
        return _dedupe_bindings(binding for grp in groups for binding in grp)

    combined = list(groups[0])
    for grp in groups[1:]:
        next_combined: list[ConcreteBinding] = []
        for left in combined:
            for right in grp:
                merged = _merge_binding(left, right)
                if merged is not None:
                    next_combined.append(merged)
        combined = next_combined
    return _dedupe_bindings(combined)


def _iter_trigger_bindings(
    matching_inputs: Iterable[ComponentIdLike],
    all_bindings: tuple[ConcreteBinding, ...],
    trigger_id: str,
) -> Iterable[ConcreteBinding]:
    for tpl_id in matching_inputs:
        if has_wildcard(tpl_id, WILDCARD_MATCH_ONLY):
            trigger_binding = extract_match_binding(tpl_id, trigger_id)
            if trigger_binding is None:
                continue
            matched = False
            for binding in all_bindings:
                if _merge_binding(binding, trigger_binding) == tuple(sorted(binding)):
                    matched = True
                    yield binding
            if not matched:
                yield trigger_binding
        elif has_wildcard(tpl_id, WILDCARD_ALLSMALLER_ONLY):
            smaller_vals = extract_allsmaller_values(tpl_id, trigger_id)
            for binding in all_bindings:
                b_map = dict(binding)
                if all(k in b_map and _is_smaller(v, b_map[k]) for k, v in smaller_vals.items()):
                    yield binding
        else:
            yield from all_bindings


def bindings_for_trigger(
    template_inputs: Sequence[tuple[ComponentIdLike, str]],
    match_templates: Sequence[ComponentIdLike],
    trigger: tuple[str, str],
    mounted_ids: Sequence[str],
) -> tuple[ConcreteBinding, ...]:
    """Determine which `MATCH` bindings should fire when `trigger = (id, prop)` changes."""
    trigger_id, trigger_prop = trigger
    matching_inputs = (
        tpl_id
        for tpl_id, tpl_prop in template_inputs
        if tpl_prop == trigger_prop and matches_trigger_template(tpl_id, trigger_id)
    )
    first = next(matching_inputs, None)
    if first is None:
        return ()

    all_bindings = enumerate_match_bindings(match_templates, mounted_ids)
    if all_bindings == ((),):
        return ((),)

    return _dedupe_bindings(
        _iter_trigger_bindings(chain((first,), matching_inputs), all_bindings, trigger_id)
    )
