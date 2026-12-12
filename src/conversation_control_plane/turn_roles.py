"""What a turn's text is to the open work: closed sets the host answers and the kernel reads.

The kernel never reads a product's chip grammar or its notion of a process paste. It asks the
host two questions about the text of a turn and receives members of closed sets:

``finite_act(text, open_task=..., payload=...)`` — the finite roles the text plays for the open
work. A text may play more than one (an advance chip is also a control chip), so the answer is a
set; the empty set means none.

* ``CONTROL`` — a chip or card submit of the open work: never a name, topic, domain or new task.
* ``ADVANCE`` — advances the open draft where it is; never hands the work to its successor.
* ``COMMIT`` — hands the open draft to its successor (interpret, finalize, save the draft).
* ``SAVE`` — confirms the save gate the open task awaits.
* ``CHIP`` — one of the host's finite chips: its text is never a name, title or topic.
* ``DETOUR`` — asks for a surface the open draft yields to as a detour, without leaving it.

``material(text)`` — what kind of work material the text carries:

* ``SEED`` — a process body: the work itself, to be extracted.
* ``SPEC`` — a rich specification of a process, enough to open a new draft.
* ``ORDERED_STEPS`` — an explicit ordered list of steps.
"""
from __future__ import annotations

CONTROL = "control"
ADVANCE = "advance"
COMMIT = "commit"
SAVE = "save"
CHIP = "chip"
DETOUR = "detour"

FINITE_ACT_ROLES: frozenset[str] = frozenset({CONTROL, ADVANCE, COMMIT, SAVE, CHIP, DETOUR})

SEED = "seed"
SPEC = "spec"
ORDERED_STEPS = "ordered_steps"

MATERIAL_KINDS: frozenset[str] = frozenset({SEED, SPEC, ORDERED_STEPS})


def finite_act(text: str, *, open_task=None, payload=None) -> frozenset[str]:
    """The host's finite roles for ``text``, restricted to the closed set; never raises."""
    from conversation_control_plane.host import HOST

    try:
        roles = HOST.perception.finite_act(text, open_task=open_task, payload=payload)
    except Exception:  # noqa: BLE001 — an unreadable answer claims nothing
        return frozenset()
    return frozenset(roles or ()) & FINITE_ACT_ROLES


def material(text: str) -> frozenset[str]:
    """The host's material kinds for ``text``, restricted to the closed set; never raises."""
    from conversation_control_plane.host import HOST

    try:
        kinds = HOST.perception.material(text)
    except Exception:  # noqa: BLE001
        return frozenset()
    return frozenset(kinds or ()) & MATERIAL_KINDS
