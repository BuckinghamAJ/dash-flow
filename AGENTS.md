When implementing work, always ingest `.agents/STANDARDS.md` and `.agents/LANGUAGE.md` to make sure code aligns with the project's standards and ubiquitous language.

After implementing code, always run Ty, Ruff, and pytest (which includes `tests/test_standards.py` enforcing the AST/architecture standards):

Commands:
```sh
uv run ty check --no-progress --fix
uv run ruff check --fix . && uv run ruff format --check .
uv run pytest
```
