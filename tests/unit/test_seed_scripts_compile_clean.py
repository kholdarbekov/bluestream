"""Every seed script compiles without a warning: the deploy runs them by hand on prod, and a `SyntaxWarning` (an
invalid escape such as `\\`` in a docstring) prints on every run and buries the lines that matter."""

import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEEDS = sorted((ROOT / "scripts").glob("seed_*.py"))


@pytest.mark.unit
def test_there_are_seed_scripts():
    assert SEEDS


@pytest.mark.unit
@pytest.mark.parametrize("path", SEEDS, ids=lambda path: path.name)
def test_a_seed_script_compiles_without_a_warning(path):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
