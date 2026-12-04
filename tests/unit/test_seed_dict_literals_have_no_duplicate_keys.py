"""A dict literal that repeats a key silently keeps only the last value; seeds must never do that."""
import ast
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _duplicate_keys():
    found = []
    for path in sorted(SCRIPTS.glob("seed_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            seen = set()
            for key in node.keys:
                if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                    continue
                if key.value in seen:
                    found.append(f"{path.name}:{key.lineno} {key.value}")
                seen.add(key.value)
    return found


def test_no_seed_dict_literal_repeats_a_key():
    assert _duplicate_keys() == []
