# Python Coding Standards

## 1. Immutability by default
- Domain objects are `@dataclass(frozen=True, slots=True)`; small fixed tuples may be `NamedTuple`.
  - Deliberately mutable stateful classes (e.g. a daemon's runtime state or an internal builder) must be explicitly allowlisted in `ALLOWED_MUTABLE_DATACLASSES` in `tests/test_standards.py`.
- **No in-place mutation.** Manipulation produces a new object: `dataclasses.replace(obj, field=x)` or Pydantic `model_copy(update={...})`.
  - If you need a more complex mutation, make a function that returns a new instance.
- Mutable defaults forbidden — use `field(default_factory=...)` or immutable tuples.
- Module-level mutable state forbidden; internal mutation (caching/normalization) only via explicit `object.__setattr__` and documented.

## 2. Validate at the boundary
- Every ingress (HTTP, CLI, env vars, queues, third-party API responses) is a validation boundary: parse once with **Pydantic v2** into a typed model, then trust the data inward. **Don't re-validate inside functions** ("parse, don't validate").
- Inbound models: `extra="forbid"`, strict/constrained types (`StrictInt`, `Field(ge=0)`, enums not magic strings).
  - Third-party wire models that intentionally ignore unmodeled upstream fields must be explicitly allowlisted in `ALLOWED_EXTRA_MODELS` in `tests/test_standards.py`.
- Env/CLI config lives in one `config.py` (frozen Pydantic model or `pydantic-settings`) — no scattered `os.environ` / `os.getenv` in `src/`.
- Raw dicts never cross layer boundaries; third-party responses are wrapped by a parser that returns a model or raises a domain error.
- Validation failures become structured domain errors — never swallowed.

## 3. Hard primitives & typed errors
- Full type hints everywhere; checked by **ty** and Ruff `ANN`.
- IDs are `NewType`s (`ComponentId = NewType("ComponentId", str)`); choice sets are `StrEnum`/`Enum`/`Literal` — no magic strings.
- Ranges via `Annotated[int, Gt(0)]` or constrained types; units via named types.
- `None` is part of the signature (`-> Order | None`); never return `None` to mean "error" — raise typed domain exceptions.
- Define a package exception hierarchy (`errors.py`, e.g. `DijError` base class). Never raise bare `RuntimeError` or `Exception` in `src/`, and never catch broad exceptions for control flow.
- tz-aware datetimes only (`datetime.now(UTC)`); `Decimal` for money, never `float`.
- Utilize generators whenever possible instead of materializing unnecessary intermediate lists.

## 4. Interfaces & module boundaries
- Structural typing via `Protocol` for dependencies (mockable in tests); composition over inheritance.
- Functions over stateless classes; a class is for state.
- Keyword-only params for booleans/optionals (`def render(*, theme, header)`); explicit params, no `**kwargs` passthroughs.
- No hidden I/O in core logic — I/O at the edges; core functions take data in, return data out.
- **No circular imports and no cross-module private imports** (`from pkg.mod import _helper` is forbidden). If a helper is needed by another module, promote it to a public API or shared module.
- **CLI vs. library separation**: `cli.py` is a thin presentation and arg-parsing shell. Library modules return structured data and never call `print()`. Core and daemon modules never import `cli.py`.

## 5. Smell rules
- Functions are one cohesive **unit of work** at a single level of abstraction (~75 lines is a smell check, not a hard limit). Split when a function mixes distinct responsibilities, regardless of length; ≤ 5 params (bundle in a frozen dataclass).
- Cyclomatic complexity ≤ 12 (TNA: MUST ≤ 20, SHOULD ≤ 12).
- Early returns / guard clauses over nesting; no boolean flag params — split the function or make them keyword-only.
- Absolute imports only; no `import *`; f-strings only; prefer `pathlib.Path` over `os.path`.
- Logging via `logging` (structured), never `print` in libraries; `logger.exception` in except blocks.
- Detached child processes must never hold unread `subprocess.PIPE`s (redirect to a log file or `DEVNULL`).
- Rule of three before abstracting; no speculative generics or config dicts.
- No divider/section comments (`# --- ... ---` or `# === ... ===`). If a file needs section dividers, split it into modules instead.

## 6. Testing
- Write code with as many pure functions as possible — clear input and output to test against.
- IMPORTANT: Keep mocking responses to a minimum. Integration tests are better 9 times out of 10.
- If implementing integration tests with external services, utilize test containers for easy cleanup.

## 7. Automated Enforcement Map

Every rule below is enforced automatically by `ty`, `ruff`, or `tests/test_standards.py` (run via `uv run pytest`):

| Rule | Enforcer | Opt-out / Notes |
|---|---|---|
| Frozen + slotted dataclasses | `tests/test_standards.py` | Centralized `ALLOWED_MUTABLE_DATACLASSES` |
| Pydantic `extra="forbid"` | `tests/test_standards.py` | Centralized `ALLOWED_EXTRA_MODELS` |
| No scattered `os.environ` / `os.getenv` | `tests/test_standards.py` | Allowed in `config.py` and `tests/` |
| No bare `RuntimeError` raises | `tests/test_standards.py` | Raise a `DijError` subclass |
| No cross-module private imports | `tests/test_standards.py` | Promote to public API |
| Acyclic & unidirectional module layers | `tests/test_standards.py` | `MODULE_LAYERS` in `tests/test_standards.py` |
| No `# ---` / `# ===` divider comments | `tests/test_standards.py` | Split into modules instead |
| Full type annotations & no `Any` | `ty` + Ruff `ANN001,ANN201,ANN202,ANN401` | — |
| Absolute imports only | Ruff `TID252` | — |
| No `print()` in libraries | Ruff `T20` | Allowed in `cli.py` and `tests/` |
| No blind `except Exception` | Ruff `BLE001` | Explicit `# noqa: BLE001` with reason at boundaries |
| tz-aware datetimes | Ruff `DTZ` | — |
| Keyword-only booleans | Ruff `FBT` | — |
| Complexity ≤ 12, args ≤ 5 | Ruff `C901`, `PLR0913` | — |
| `pathlib` over `os.path` | Ruff `PTH` | — |
| `logger.exception` in except blocks | Ruff `TRY400` | — |
