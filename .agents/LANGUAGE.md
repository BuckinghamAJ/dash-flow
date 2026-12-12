# Ubiquitous Language

Canonical terms used across `src/dash_flow/`, `tests/`, CLI JSON output, and documentation.

| Concept | Canonical Term | Avoid / Legacy Term |
|---|---|---|
| Registered Dash callback | `Callback` / `callbacks` | `CallbackSpec`, `dep`, `deps`, `dependencies` |
| Endpoint client (in-process Flask or HTTP) | `AppClient` (`open_client`, `from_app`, `connect_url`) | `AppSession`, `session`, `attach`, `StatefulAppSession` |
| Remembered browser-tab prop overrides | `SessionState` (`props_by_id: Mapping[str, Mapping[str, JsonValue]]`) | flat `"id.prop"` dict, `_by_id_cache` |
| Component prop snapshot map (`{id: {prop: val}}`) | `page_props: dict[str, JsonObj]` | `working`, `current`, `props_by_id`, `by_id`, `prev_props` |
| App import location (`"pkg.mod:app"` or `"app.py"`) | `app_target` | `spec`, `app_spec` |
| Prop reference (`"id.prop"` or `"id.prop.nested.0"`) | `prop_path` | `spec`, `target` |
| Prop update string (`"id.prop=value"`) | `prop_assignment` | `spec`, `set_spec` |
| Single prop update value | `PropChange(id, prop, value)` | `InputSetting` |
| Triggers from previous cascade step | `changed_props` | `frontier`, `frontier_set` |
| Components mounted/unmounted via `children` | `MountDiff(NamedTuple)` (`.added`, `.removed`) | `_MountedChildrenChange`, `deltas` |
| Callbacks queued for current cascade step | `callbacks_to_run` | `pending` |
| Cascade loop counter | `step` | `waves` |
| Clientside callbacks skipped by engine | `skipped_client_callbacks` | `blocked`, `not_run`, `last_not_run` |
| Wildcard pattern matching | `can_trigger_pattern`, `matches_pattern`, `find_matching_ids`, `MatchValues`, inline `WildcardKind` | `matches_trigger_template`, `matches_template`, `match_mounted`, `ConcreteBinding`, `WILDCARD_*` aliases |
| Reading a prop (with `id` / `n_clicks` defaults) | `read_prop` | `_old_value` |
| Multi-page root shell layout | `shell_layout` | `raw_layout` |
| Loading a page & running initial callbacks in `Flow` | `load_page` | `apply_initial` |
| User-defined concrete ID (not `_pages_*`, not wildcard) | `_is_concrete_user_id` | `_is_external` |
| Snapshot option extraction / simple-value check | `extract_option_values`, `_is_simple_value` | `_simplify`, `_simplifiable` |
