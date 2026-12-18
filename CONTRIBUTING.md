# Contributing

Thanks for your interest in StreamScribe for Python. The wire format is
frozen and shared with the .NET implementation (the source of truth — see
the [WIRE-SPEC](https://github.com/mar3ksoftware/StreamScribe/blob/master/docs/WIRE-SPEC.md));
this port never changes it independently. If a change would alter any
vector in `fixtures/golden/`, it is a protocol change and belongs in the
.NET repo first.

## Development setup

Requires Python ≥ 3.9. Zero runtime dependencies (`brotli` is an optional
extra):

```sh
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
ruff check streamscribe tests    # optional lint (config in pyproject.toml)
deactivate
```

Requires-python >= 3.9 is a hard constraint: no `match` statements, no
`X | Y` annotations at runtime, no 3.10+ APIs without fallbacks.

## Standards

- Editor settings live in `.editorconfig`; lint rules in
  `pyproject.toml` (`[tool.ruff]`). Keep both green.
- Package metadata (version, license, extras) lives only in
  `pyproject.toml`; `requirements.txt` / `requirements-dev.txt` are thin
  editable-install pointers at it — never duplicate version pins there.
- New wire behavior needs golden-vector coverage: decode + byte-identical
  re-encode against `fixtures/golden/`, plus native-value tests
  (`Decimal`, `uuid.UUID`, aware `datetime`) where the mapping is Pythonic.
- Keep the README's API summary and parity notes in sync when the surface
  changes. Published versions are immutable — never republish an existing
  version number to PyPI.
