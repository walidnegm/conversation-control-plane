"""Write docs/host-reference.md from the code: every registration call, spec, table and host member.

    python scripts/generate_host_reference.py          # rewrite the document
    python scripts/generate_host_reference.py --check  # exit 1 if it is stale or something is undocumented

The document is generated so it cannot drift from the kernel; tests/test_host_reference.py fails
when it is stale or when a table, a host member, a spec field or a registration call has no
description.
"""
from __future__ import annotations

import ast
import dataclasses
import inspect
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "host-reference.md"
sys.path.insert(0, str(ROOT / "src"))

from conversation_control_plane import (  # noqa: E402
    agent_spec,
    host,
    kind_spec,
    tables,
    task_phase_registry,
    turn_decision_contract,
)

#: The calls a host makes at start-up, in the order it usually makes them.
REGISTRATION_CALLS = (
    (turn_decision_contract, "register_acts"),
    (turn_decision_contract, "extend_kernel_act"),
    (turn_decision_contract, "register_continue_meanings"),
    (turn_decision_contract, "register_evidence"),
    (turn_decision_contract, "register_evidence_rule"),
    (turn_decision_contract, "register_finite_act"),
    (kind_spec, "register_kinds"),
    (agent_spec, "register_agents"),
    (tables, "register_tables"),
    (host, "register"),
    (host, "check"),
)

#: The values a host builds and passes to those calls, or receives in its callbacks.
SPECS = (
    turn_decision_contract.ActSpec,
    kind_spec.KindSpec,
    kind_spec.WhatFollows,
    agent_spec.AgentSpec,
    turn_decision_contract.EvidenceRule,
    turn_decision_contract.TurnView,
    task_phase_registry.PhaseEnvelope,
)


def _sig(fn: object) -> inspect.Signature:
    try:
        return inspect.signature(fn, eval_str=True)
    except Exception:  # noqa: BLE001 — an annotation that cannot be evaluated stays a string
        return inspect.signature(fn)


def _first_paragraph(doc: str | None) -> str:
    text = inspect.cleandoc(doc or "")
    return " ".join(text.split("\n\n")[0].split())


def _comment_docs(cls: type) -> dict[str, str]:
    """``#:`` comments above each class attribute, from the source."""
    src = textwrap.dedent(inspect.getsource(cls))
    lines = src.splitlines()
    out: dict[str, str] = {}
    for node in ast.parse(src).body[0].body:
        target = getattr(node, "target", None) or (node.targets[0] if isinstance(node, ast.Assign) else None)
        name = getattr(target, "id", None)
        if name is None and isinstance(node, ast.FunctionDef):
            continue
        if name is None:
            continue
        i = node.lineno - 2
        # One comment may describe consecutive attributes: skip attribute lines up to it.
        while i >= 0 and lines[i].strip() and not lines[i].strip().startswith(("#", '"""')) \
                and ":" in lines[i] and not lines[i].rstrip().endswith(":"):
            i -= 1
        got: list[str] = []
        while i >= 0 and lines[i].strip().startswith("#:"):
            got.insert(0, lines[i].strip()[2:].strip())
            i -= 1
        if got:
            out[name] = " ".join(got)
    return out


def _docstring_fields(cls: type) -> dict[str, str]:
    """Fields described in the class docstring as ``name   description`` rows."""
    out: dict[str, str] = {}
    current = None
    for line in inspect.cleandoc(cls.__doc__ or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("``") and "``" in stripped[2:]:
            name, _, rest = stripped[2:].partition("``")
            current = name
            out[name] = rest.strip()
        elif current and stripped and line.startswith(" "):
            out[current] += " " + stripped
        else:
            current = None
    return out


def _field_docs(cls: type) -> dict[str, str]:
    return {**_docstring_fields(cls), **_comment_docs(cls)}


def _type_name(t: object) -> str:
    s = t if isinstance(t, str) else getattr(t, "__name__", None) or repr(t)
    return str(s).replace("typing.", "").replace("collections.abc.", "").replace("conversation_control_plane.", "")


def _default(f: dataclasses.Field) -> str:
    if f.default is not dataclasses.MISSING:
        return repr(f.default)
    if f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
        v = f.default_factory()  # type: ignore[misc]
        return "empty" if not v else repr(v)
    return "required"


_PREFIXES = ("typing.", "collections.abc.", "conversation_control_plane.", "turn_decision_contract.",
             "kind_spec.", "agent_spec.", "task_phase_registry.")


def _clean(s: str) -> str:
    """Module prefixes off, reST markup to Markdown."""
    for p in _PREFIXES:
        s = s.replace(p, "")
    s = re.sub(r":(?:data|func|class|mod|attr):`~?([^`]+)`", r"`\1`", s)
    return s.replace("``", "`")


def _cell(s: str) -> str:
    return _clean(s).replace("|", "\\|").replace("\n", " ")


def missing() -> list[str]:
    """Everything the reference cannot describe."""
    out: list[str] = []
    for mod, name in REGISTRATION_CALLS:
        if not _first_paragraph(getattr(mod, name).__doc__):
            out.append(f"registration call {mod.__name__}.{name}")
    for cls in SPECS:
        if not _first_paragraph(cls.__doc__):
            out.append(f"spec {cls.__name__}")
        docs = _field_docs(cls)
        out += [f"field {cls.__name__}.{f.name}" for f in dataclasses.fields(cls) if not docs.get(f.name)]
    for area, cls in host._AREA_TYPES.items():
        if not _first_paragraph(cls.__doc__):
            out.append(f"host area {area}")
        consts = _comment_docs(cls)
        for name, value in host._members(cls).items():
            if inspect.isfunction(value):
                if not _first_paragraph(value.__doc__):
                    out.append(f"host member {area}.{name}")
            elif not consts.get(name):
                out.append(f"host member {area}.{name}")
    return out


def render() -> str:
    w: list[str] = []
    a = w.append
    a("# Host registration reference")
    a("")
    a("<!-- Generated by scripts/generate_host_reference.py from the code. Do not edit by hand. -->")
    a("")
    a(f"Host interface version **{host.HOST_INTERFACE_VERSION}**. A host plugs into the kernel only through")
    a("what is listed here, once, at start-up. For what each concept is and why it is registered, read")
    a("[the adopter guide](adopter-guide.md); this page is the exact list.")
    a("")
    a("## Registration calls")
    a("")
    a("| Call | Signature | What it does |")
    a("|------|-----------|--------------|")
    for mod, name in REGISTRATION_CALLS:
        fn = getattr(mod, name)
        sig = str(_sig(fn)).replace("conversation_control_plane.", "")
        a(f"| `{mod.__name__.split('.')[-1]}.{name}` | `{_cell(sig)}` | {_cell(_first_paragraph(fn.__doc__))} |")
    a("")
    a("## Specs")
    a("")
    for cls in SPECS:
        docs = _field_docs(cls)
        a(f"### `{cls.__name__}` ({cls.__module__.split('.')[-1]})")
        a("")
        a(_clean(_first_paragraph(cls.__doc__)))
        a("")
        a("| Field | Type | Default | Meaning |")
        a("|-------|------|---------|---------|")
        for f in dataclasses.fields(cls):
            a(f"| `{f.name}` | `{_cell(_type_name(f.type))}` | `{_cell(_default(f))}` | {_cell(docs.get(f.name, ''))} |")
        a("")
    a("## Tables")
    a("")
    a("Filled with `tables.register_tables({name: rows})`. A table nobody registers is empty, and every")
    a("rule reads an empty table as the generic default. Shapes: `set` (names), `set_map` (name → set of")
    a("names), `sequence` (ordered rows), `map` (name → value).")
    a("")
    a("| Table | Shape | A row means | Read by |")
    a("|-------|-------|-------------|---------|")
    for name, shape, doc, module in tables.declared():
        a(f"| `{name}` | {shape} | {_cell(doc)} | `{module.split('.')[-1]}` |")
    a("")
    a("## Host areas")
    a("")
    a("Registered with `host.register(\"<area>\", member=value, ...)`. A member's signature is its")
    a("contract: a function must accept every parameter listed. The default is what the kernel gets")
    a("when the host registers nothing.")
    a("")
    for area, cls in host._AREA_TYPES.items():
        consts = _comment_docs(cls)
        required = " Required members: " + ", ".join(f"`{m}`" for m in sorted(cls._required)) + "." if cls._required else ""
        a(f"### `{area}`")
        a("")
        a(_clean(_first_paragraph(cls.__doc__)) + required)
        a("")
        a("| Member | Contract | Meaning |")
        a("|--------|----------|---------|")
        for name, value in host._members(cls).items():
            if inspect.isfunction(value):
                full = _sig(value)
                sig = full.replace(parameters=list(full.parameters.values())[1:])
                contract = f"{name}{sig}"
                doc = _first_paragraph(value.__doc__)
            else:
                contract = f"{name}: {type(value).__name__}"
                doc = consts.get(name, "")
            a(f"| `{name}` | `{_cell(contract)}` | {_cell(doc)} |")
        a("")
    return "\n".join(w)


def main(argv: list[str]) -> int:
    gaps = missing()
    if gaps:
        print("undocumented:\n  " + "\n  ".join(gaps), file=sys.stderr)
        return 1
    text = render()
    if "--check" in argv:
        if not DOC.is_file() or DOC.read_text(encoding="utf-8") != text:
            print(f"{DOC.relative_to(ROOT)} is stale: run python scripts/generate_host_reference.py", file=sys.stderr)
            return 1
        return 0
    DOC.parent.mkdir(exist_ok=True)
    DOC.write_text(text, encoding="utf-8")
    print(f"wrote {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
