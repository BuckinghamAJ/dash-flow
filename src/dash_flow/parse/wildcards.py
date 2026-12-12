"""Pure pattern-matching helpers for Dash wildcard IDs (`MATCH`, `ALL`, `ALLSMALLER`)."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from enum import StrEnum
from itertools import chain

from dash_flow.parse.ids import (
    ComponentIdLike,
    JsonObj,
    JsonValue,
    canonical_id,
    dict_id_view,
)


class WildcardKind(StrEnum):
    """Dash pattern-matching wildcard token (or `NONE` for concrete values)."""

    MATCH = "MATCH"
    ALL = "ALL"
    ALLSMALLER = "ALLSMALLER"
    NONE = "NONE"


type MatchValues = tuple[tuple[str, JsonValue], ...]

_ALL_WILDCARDS = (WildcardKind.MATCH, WildcardKind.ALL, WildcardKind.ALLSMALLER)
_MISSING = object()


def wildcard_kind(value: object) -> WildcardKind:
    """Return `MATCH`, `ALL`, `ALLSMALLER`, or `NONE` for a serialized Dash wildcard."""
    if isinstance(value, (list, tuple)) and len(value) == 1:
        item = value[0]
        if item == WildcardKind.MATCH:
            return WildcardKind.MATCH
        if item == WildcardKind.ALL:
            return WildcardKind.ALL
        if item == WildcardKind.ALLSMALLER:
            return WildcardKind.ALLSMALLER
    return WildcardKind.NONE


def has_wildcard(
    raw_id: ComponentIdLike,
    kinds: Collection[WildcardKind] = _ALL_WILDCARDS,
) -> bool:
    """Whether `raw_id` is a dict ID containing any wildcard in `kinds`."""
    parsed = dict_id_view(raw_id)
    if parsed is None:
        return False
    return any(wildcard_kind(val) in kinds for val in parsed.values())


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


def matches_pattern(
    template_id: ComponentIdLike,
    concrete_id: str,
    binding: Mapping[str, JsonValue] | None = None,
) -> bool:
    """Whether `concrete_id` matches `template_id` under an optional `MATCH` binding."""
    t_dict = dict_id_view(template_id)
    if t_dict is None:
        return canonical_id(template_id) == canonical_id(concrete_id)
    c_dict = dict_id_view(concrete_id)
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
    match wildcard_kind(template_val):
        case WildcardKind.NONE:
            return _values_equal(template_val, concrete_val)
        case WildcardKind.MATCH:
            return key not in binding or _values_equal(concrete_val, binding[key])
        case WildcardKind.ALLSMALLER:
            return key in binding and _is_smaller(concrete_val, binding[key])
        case WildcardKind.ALL:
            return True


def can_trigger_pattern(template_id: ComponentIdLike, concrete_id: str) -> bool:
    """Whether `concrete_id` matches `template_id`'s fixed keys and key set."""
    t_dict = dict_id_view(template_id)
    if t_dict is None:
        return canonical_id(template_id) == canonical_id(concrete_id)
    c_dict = dict_id_view(concrete_id)
    if c_dict is None or t_dict.keys() != c_dict.keys():
        return False
    return all(
        wildcard_kind(t_val) is not WildcardKind.NONE
        or _values_equal(t_val, c_dict.get(key, _MISSING))
        for key, t_val in t_dict.items()
    )


def extract_match_values(template_id: ComponentIdLike, concrete_id: str) -> MatchValues | None:
    """Extract sorted `(key, value)` pairs for `MATCH` wildcards, or None on mismatch."""
    t_dict = dict_id_view(template_id)
    if t_dict is None:
        return () if canonical_id(template_id) == canonical_id(concrete_id) else None
    c_dict = dict_id_view(concrete_id)
    if c_dict is None or t_dict.keys() != c_dict.keys():
        return None
    pairs: list[tuple[str, JsonValue]] = []
    for key in sorted(t_dict):
        t_val = t_dict[key]
        kind = wildcard_kind(t_val)
        if kind is WildcardKind.NONE:
            if not _values_equal(t_val, c_dict[key]):
                return None
        elif kind is WildcardKind.MATCH:
            pairs.append((key, c_dict[key]))
    return tuple(pairs)


def extract_allsmaller_values(template_id: ComponentIdLike, concrete_id: str) -> JsonObj:
    """Return `{key: concrete_val}` for every `ALLSMALLER` key on a matched template."""
    t_dict = dict_id_view(template_id)
    c_dict = dict_id_view(concrete_id)
    if t_dict is None or c_dict is None:
        return {}
    return {
        key: c_dict[key]
        for key, t_val in t_dict.items()
        if wildcard_kind(t_val) is WildcardKind.ALLSMALLER and key in c_dict
    }


def find_matching_ids(
    template_id: ComponentIdLike,
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue] | None = None,
) -> tuple[str, ...]:
    """Return canonical IDs from `mounted_ids` matching `template_id` in layout order."""
    return tuple(cid for cid in mounted_ids if matches_pattern(template_id, cid, binding))


def _dedupe_match_values(bindings: Iterable[MatchValues]) -> tuple[MatchValues, ...]:
    seen: set[str] = set()
    ordered: list[MatchValues] = []
    for binding in bindings:
        normalized = tuple(sorted(binding))
        marker = json.dumps(normalized, separators=(",", ":"))
        if marker not in seen:
            seen.add(marker)
            ordered.append(normalized)
    return tuple(ordered)


def _merge_match_values(left: MatchValues, right: MatchValues) -> MatchValues | None:
    merged = dict(left)
    for key, val in right:
        if key in merged and not _values_equal(merged[key], val):
            return None
        merged[key] = val
    return tuple(sorted(merged.items()))


def _match_values_for_template(
    template_id: ComponentIdLike, mounted_ids: Sequence[str]
) -> tuple[MatchValues, ...]:
    extracted = (
        binding
        for cid in mounted_ids
        if (binding := extract_match_values(template_id, cid)) is not None
    )
    return _dedupe_match_values(extracted)


def enumerate_match_values(
    template_ids: Iterable[ComponentIdLike], mounted_ids: Sequence[str]
) -> tuple[MatchValues, ...]:
    """Enumerate all concrete `MATCH` bindings observable across `mounted_ids`."""
    match_templates = [tpl for tpl in template_ids if has_wildcard(tpl, (WildcardKind.MATCH,))]
    if not match_templates:
        return ((),)

    groups = [_match_values_for_template(tpl, mounted_ids) for tpl in match_templates]
    key_sets = [{key for key, _ in grp[0]} for grp in groups if grp]
    if len(key_sets) <= 1 or all(ks == key_sets[0] for ks in key_sets):
        return _dedupe_match_values(binding for grp in groups for binding in grp)

    combined = list(groups[0])
    for grp in groups[1:]:
        next_combined: list[MatchValues] = []
        for left in combined:
            for right in grp:
                merged = _merge_match_values(left, right)
                if merged is not None:
                    next_combined.append(merged)
        combined = next_combined
    return _dedupe_match_values(combined)


def _iter_trigger_match_values(
    matching_inputs: Iterable[ComponentIdLike],
    all_bindings: tuple[MatchValues, ...],
    trigger_id: str,
) -> Iterable[MatchValues]:
    for tpl_id in matching_inputs:
        if has_wildcard(tpl_id, (WildcardKind.MATCH,)):
            trigger_binding = extract_match_values(tpl_id, trigger_id)
            if trigger_binding is None:
                continue
            matched = False
            for binding in all_bindings:
                if _merge_match_values(binding, trigger_binding) == tuple(sorted(binding)):
                    matched = True
                    yield binding
            if not matched:
                yield trigger_binding
        elif has_wildcard(tpl_id, (WildcardKind.ALLSMALLER,)):
            smaller_vals = extract_allsmaller_values(tpl_id, trigger_id)
            for binding in all_bindings:
                b_map = dict(binding)
                if all(k in b_map and _is_smaller(v, b_map[k]) for k, v in smaller_vals.items()):
                    yield binding
        else:
            yield from all_bindings


def match_values_for_trigger(
    template_inputs: Sequence[tuple[ComponentIdLike, str]],
    match_templates: Sequence[ComponentIdLike],
    trigger: tuple[str, str],
    mounted_ids: Sequence[str],
) -> tuple[MatchValues, ...]:
    """Determine which `MATCH` bindings should fire when `trigger = (id, prop)` changes."""
    trigger_id, trigger_prop = trigger
    matching_inputs = (
        tpl_id
        for tpl_id, tpl_prop in template_inputs
        if tpl_prop == trigger_prop and can_trigger_pattern(tpl_id, trigger_id)
    )
    first = next(matching_inputs, None)
    if first is None:
        return ()

    all_bindings = enumerate_match_values(match_templates, mounted_ids)
    if all_bindings == ((),):
        return ((),)

    return _dedupe_match_values(
        _iter_trigger_match_values(chain((first,), matching_inputs), all_bindings, trigger_id)
    )
