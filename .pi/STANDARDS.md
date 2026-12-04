# Python Coding Standards

## 1. Immutability by default
- Domain objects are `@dataclass(frozen=True, slots=True)`; small fixed tuples may be `NamedTuple`.
- **No in-place mutation.** Manipulation produces a new object: `dataclasses.replace(obj, field=x)`.
  - If you need a more complex mutation, make a function that returns a new instance of the Dataclass.
- Mutable defaults forbidden — use `field(default_factory=list)`.
- Module-level mutable state forbidden; internal mutation (caching) only via explicit `object.__setattr__` and documented.

## 2. Validate at the boundary
- Every ingress (HTTP, CLI, env vars, queues, third-party API responses) is a validation boundary: parse once with **Pydantic v2** into a typed model, then trust the data inward. **Don't re-validate inside functions** ("parse, don't validate").
- Inbound models: `extra="forbid"`, strict/constrained types (`StrictInt`, `Field(ge=0)`, enums not magic strings).
- Env/CLI config lives in one `config.py` using `pydantic-settings` — no scattered `os.environ`.
- Raw dicts never cross layer boundaries; third-party responses are wrapped by a parser that returns a model or raises a domain error.
- Validation failures become structured errors — never swallowed.

## 3. Hard primitives
- Full type hints everywhere; checked by **ty**.
- IDs are `NewType`s (`OrderId = NewType("OrderId", int)`); choice sets are `Enum`/`Literal` — no magic strings.
- Ranges via `Annotated[int, Gt(0)]` or constrained types; units via named types (`Temperature`, not bare `float`).
- `None` is part of the signature (`-> Order | None`); never return `None` to mean "error" — raise typed exceptions.
- tz-aware datetimes only (`datetime.now(UTC)`); `Decimal` for money, never `float`.
- Utilize Generators whenever possible instead of loading a list in memory.

## 4. Interfaces
- Structural typing via `Protocol` for dependencies (mockable in tests); composition over inheritance.
- Functions over stateless classes; a class is for state.
- Keyword-only params for booleans/optionals (`def render(*, theme, header)`); explicit params, no `**kwargs` passthroughs.
- No hidden I/O in core logic — I/O at the edges; core functions take data in, return data out.

## 5. Smell rules
- Functions are one cohesive **unit of work** at a single level of abstraction (~75 lines is a smell check, not a hard limit). Split when a function mixes distinct responsibilities, regardless of length; ≤ 5 params (bundle in a frozen dataclass).
- cyclomatic complexity ≤ 12 (TNA: MUST ≤ 20, SHOULD ≤ 12); 
- Early returns / guard clauses over nesting; no boolean flag params — split the function.
- Absolute imports (TNA: SHOULD); no `import *`; f-strings only.
- Logging via `logging` (structured), never `print` in libraries; `logger.exception` in except blocks.
- Rule of three before abstracting; no speculative generics or config dicts.
- No divider/section comments (`# --- ... ---`). If a file needs section dividers, split it into modules instead.

## 6. Testing
- We want to write code that provides as many "pure functions" as possible clear input and output to test against. 
- IMPORTANT: Keep mocking responses to a minimum. Integration tests are better 9 times out of 10.
- If implementing integration tests utilize test containers for easy clean up.
