"""The recipes in docs/adopter-guide.md run as written, each on its own, against the reference host."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "adopter-guide.md"


def _recipes() -> tuple[str, list[tuple[str, str]]]:
    """The setup block, and each recipe's heading with its code, in order."""
    text = GUIDE.read_text(encoding="utf-8")
    section = text.split("## Recipes", 1)[1].split("\n## ", 1)[0]
    setup, *parts = re.split(r"^### (.+)$", section, flags=re.M)
    blocks = lambda s: "\n".join(re.findall(r"```python\n(.*?)```", s, flags=re.S))  # noqa: E731
    return blocks(setup), [(parts[i], blocks(parts[i + 1])) for i in range(0, len(parts), 2)]


SETUP, RECIPES = _recipes()


def test_the_guide_has_its_recipes() -> None:
    assert "desk" in SETUP
    assert [name for name, _ in RECIPES] == [
        "Add an act",
        "Add a kind of work, with the agent that owns it",
        "Add a pick-list family",
    ]
    assert all(code.strip() for _, code in RECIPES)


@pytest.mark.parametrize("name,code", RECIPES, ids=[n for n, _ in RECIPES])
def test_a_recipe_runs_as_written(name: str, code: str) -> None:
    script = "import logging\nlogging.basicConfig(level=logging.ERROR)\n" + SETUP + "\n" + code
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True,
                          env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"})
    assert done.returncode == 0, f"{name}:\n{done.stderr[-3000:]}"
