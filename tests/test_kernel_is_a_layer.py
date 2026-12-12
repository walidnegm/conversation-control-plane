"""The kernel is a layer: it imports nothing of any host.

A host plugs in through ``conversation_control_plane.host``; the kernel never
reaches back. This test fails when a module imports a host package (statically,
inside a function, or by loading every module in a clean interpreter) and when
the kernel names more host modules in strings than it does today.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "src" / "conversation_control_plane"
HOST_PACKAGES = ("api", "agent", "app")

#: Host module paths the kernel still names as DATA (kind declarations and the
#: agent registry), never as an import of its own. They leave with the
#: kind-registration pass. Shrink-only.
HOST_MODULE_STRINGS_CEILING = 8


def _modules() -> list[Path]:
    return sorted(PKG.glob("*.py"))


def test_no_module_imports_a_host_package() -> None:
    offenders = []
    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                if name.split(".")[0] in HOST_PACKAGES:
                    offenders.append(f"{path.name}:{node.lineno} {name}")
    assert not offenders, offenders


def test_every_module_imports_in_a_clean_interpreter() -> None:
    code = (
        "import importlib, json, pathlib, sys\n"
        f"sys.path.insert(0, {str(PKG.parent)!r})\n"
        "failed = {}\n"
        f"for p in sorted(pathlib.Path({str(PKG)!r}).glob('*.py')):\n"
        "    name = 'conversation_control_plane' + ('' if p.stem == '__init__' else '.' + p.stem)\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except Exception as e:\n"
        "        failed[name] = repr(e)\n"
        f"host = sorted(m for m in sys.modules if m.split('.')[0] in {HOST_PACKAGES!r})\n"
        "print(json.dumps({'failed': failed, 'host': host}))\n"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["failed"] == {}
    assert result["host"] == []


def test_host_module_strings_only_shrink() -> None:
    pattern = re.compile(r"""["'](?:%s)\.[A-Za-z_.]+""" % "|".join(HOST_PACKAGES))
    found = [
        f"{path.name}:{i}"
        for path in _modules()
        for i, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line) and not line.lstrip().startswith("#")
    ]
    assert len(found) <= HOST_MODULE_STRINGS_CEILING, found
