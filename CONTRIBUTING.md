# Contributing

## Setup

```bash
git clone https://github.com/barrust/dup-file-finder.git
cd dup-file-finder
python -m pip install -e . pytest pytest-cov
```

Python 3.11 or newer is required.

## Checks

CI runs these on every pull request; run them before pushing:

```bash
pytest --cov=dup_file_finder           # tests
ruff check . && ruff format --check .  # lint and formatting
ty check                               # type checking
```

`ruff` and `ty` can be run without installing them, e.g. `uvx ruff check .` and `uvx ty check`. CI pins their
versions in `.github/workflows/python-package.yml`.

## Changes

- Add user-visible changes to `CHANGELOG.md` under "Unreleased".
- Docstrings follow the Google style (`Args:`, `Returns:`); ruff enforces it for the package.
