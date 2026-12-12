# Python Coding Standards

## 1. Immutability by default
- Domain objects are `@dataclass(frozen=True, slots=True)`; small fixed tuples may be `NamedTuple`.
- **No in-place mutation.** Manipulation produces a new object: `dataclasses.replace(obj, field=x)` or Pydantic `model_copy(update={...})`.
  - If you need a more complex mutation, make a function that returns a new instance.
- Mutable defaults forbidden — use `field(default_factory=...)` or immutable tuples.
- Module-level mutable state forbidden; avoid internal caches unless measured and necessary.

## 2. Validate at the boundary
- External ingress boundaries (HTTP, CLI, env vars, third-party APIs) are parsed once with **Pydantic v2** (`extra="forbid"`, except third-party wire models that intentionally ignore unmodeled upstream fields).
- Internal domain models constructed from already-validated data use `@dataclass(frozen=True, slots=True)`.
- Env/file config lives in one `config.py` — no scattered `os.environ` / `os.getenv` in `src/`.
- Validation failures become structured domain errors — never swallowed.

## 3. Hard primitives & typed errors
- Full type hints everywhere; checked by **ty** and Ruff `ANN`.
- Choice sets are `StrEnum`/`Enum`/`Literal` — no magic strings.
- Ranges via `Annotated[int, Field(ge=1)]` or constrained types.
- `None` is part of the signature (`-> T | None`); never return `None` to mean "error" — raise typed domain exceptions.
- Define a package base exception in `errors.py`. Never raise bare `RuntimeError` or `Exception` in `src/`, and never catch broad exceptions for control flow.
- tz-aware datetimes only (`datetime.now(UTC)`).
- Utilize generators whenever possible instead of materializing unnecessary intermediate lists.

## 4. Interfaces & module boundaries
- Functions over stateless classes; a class is for state.
- Co-locate dataclass factories as `@staticmethod`s or `@classmethod`s when constructing from wire payloads.
- Keyword-only params for booleans/optionals (`def render(*, theme, header)`); explicit params, no `**kwargs` passthroughs.
- No hidden I/O in core logic — I/O at the edges; core functions take data in, return data out.
- **No circular imports and no cross-package private imports** (`from pkg.other_subpkg import _helper` is forbidden; private `_helper` imports within the same subpackage are allowed).
- **CLI vs. library separation**: `cli.py` is a thin presentation and arg-parsing shell. Library modules return structured data and never call `print()`. Core library modules never import `cli.py`.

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
- Prefer high-level structural/behavioral assertions over brittle golden text dumps or white-box internal assertions.
