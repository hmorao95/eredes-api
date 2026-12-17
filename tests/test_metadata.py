"""Packaging metadata checks: versions agree and the package ships typed."""

from __future__ import annotations

from pathlib import Path

import eredes

# Repository root (this file lives in ``tests/``).
ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    """Return the ``version`` declared in ``pyproject.toml``."""
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    return next(
        line.split('"')[1]
        for line in pyproject.splitlines()
        if line.startswith("version = ")
    )


def test_version_matches_citation():
    """The pyproject and CITATION.cff versions agree."""
    citation = (ROOT / "CITATION.cff").read_text("utf-8")
    assert f'version: "{_pyproject_version()}"' in citation


def test_version_matches_package():
    """``eredes.__version__`` matches pyproject."""
    assert eredes.__version__ == _pyproject_version()


def test_version_matches_readme_citation():
    """The README citation line names the pyproject version."""
    readme = (ROOT / "README.md").read_text("utf-8")
    assert f"(version {_pyproject_version()})" in readme


def test_package_is_typed():
    """The PEP 561 ``py.typed`` marker ships with the package."""
    assert (ROOT / "src" / "eredes" / "py.typed").is_file()


def test_public_api():
    """Everything in ``__all__`` is importable from the package."""
    for name in eredes.__all__:
        assert hasattr(eredes, name)
