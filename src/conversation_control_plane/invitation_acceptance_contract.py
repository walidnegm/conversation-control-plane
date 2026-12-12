"""Pending invitations declare what they accept; a save is idempotent.

A save completed and armed the
continuum invitation "Set value metrics". The next "save it" was proposed
``continue`` / ``confirm``; the boundary admitted it because a surface was
armed — it checked a continue's meaning only against an ACTIVE KIND's declared
meanings, and there was none — and set the owner to ``active_task`` with no
task. Nothing handled it: "nothing picked it up". The invitation was never
meant to take a save (``is_continuum_affirm`` excludes the save family), and
the committer's "already saved" reply was never reached.

Two laws, both read by the one decider (``decide_turn_act``):

1. **An invitation declares the continue meanings it accepts**, as an open
   task's kind does (``KindSpec.continue_meanings``). ``None`` says
   the invitation's own interpreter reads every reply — a declaration, not an
   omission. A continue with no task that no armed invitation accepts is a
   targeted clarification naming the invitation, never a handler miss.
   Commands are NOT invitations' business: a turn the router reads as another
   act routes to that act, and the invitation stays as it was.

2. **A save of work already saved is answered "already saved"** — no write,
   no completion, no invitation consumed. A save COMMAND is the product's own
   finite grammar (``SAVE_FAMILY_EXACT``) or the Save chip (``commit_save``),
   never a guess at free text. "Already saved" holds when nothing is open and
   the conversation's last task event is a save that completed.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import HOST as _HOST
from typing import Any, Mapping, Optional

FAILURE_CLASS = "continue_admitted_without_reader"

#: Armed surface (``TurnView.armed`` key) -> the continue meanings it accepts.
#: ``None``: the surface's own interpreter reads any reply (a pick list
#: resolves an ordinal or a name; a pending question has its resolver).
#: The kernel's own surfaces; the host adds its surfaces in ``invitation.armed_surface_accepts``.
_KERNEL_SURFACE_ACCEPTS: dict[str, Optional[frozenset[str]]] = {
    "pending_question": None,    # the question's own resolver
    "pending_switch": None,      # Switch / Stay grammar
    "list": None,                # ordinal or name against the offered list
}
_HOST_SURFACE_ACCEPTS = _tables.declare("invitation.armed_surface_accepts", _tables.MAP,
    "The host's armed surface -> the continue meanings it accepts (None: its own interpreter reads any reply).",
)


class _SurfaceAccepts(Mapping):
    """The kernel's armed surfaces and the host's, read live (a host row wins)."""

    def _all(self) -> dict[str, Optional[frozenset[str]]]:
        out = dict(_KERNEL_SURFACE_ACCEPTS)
        for surface, accepts in _HOST_SURFACE_ACCEPTS.items():
            out[surface] = None if accepts is None else frozenset(accepts)
        return out

    def __getitem__(self, surface: str) -> Optional[frozenset[str]]:
        return self._all()[surface]

    def __iter__(self):
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())


ARMED_SURFACE_ACCEPTS: Mapping[str, Optional[frozenset[str]]] = _SurfaceAccepts()


def accepting_surfaces(armed: frozenset[str] | set[str], meaning: str) -> tuple[str, ...]:
    """The armed surfaces that would read a continue with this meaning.

    An armed surface missing from the table reads everything (today's
    behaviour); a host's tests should check that every armed surface declares.
    """
    out: list[str] = []
    for surface in sorted(armed or ()):
        accepts = ARMED_SURFACE_ACCEPTS.get(surface)
        if accepts is None or meaning in accepts:
            out.append(surface)
    return tuple(out)


def is_save_command(text: str, chip_act_id: str = "") -> bool:
    """The product's finite save grammar or the Save chip — exact, never NL."""
    from conversation_control_plane.finite_confirm_grammar import (
        SAVE_FAMILY_EXACT,
        normalize_confirm_control_text,
    )

    act_id = str(chip_act_id or "").strip()
    if act_id:
        try:
            if _HOST.work.is_save_act(act_id):
                return True
        except Exception:  # noqa: BLE001 — an unreadable answer claims nothing
            pass
    return normalize_confirm_control_text(text or "") in SAVE_FAMILY_EXACT


def invitation_label(context: Mapping[str, Any] | None) -> str:
    """The open invitation's own words, for the targeted clarification."""
    ctx = context if isinstance(context, Mapping) else {}
    pin = ctx.get("pending_continuum_next_step")
    if isinstance(pin, Mapping):
        return str(pin.get("primary_send_text") or pin.get("label") or "").strip()
    return ""


__all__ = [
    "ARMED_SURFACE_ACCEPTS",
    "FAILURE_CLASS",
    "accepting_surfaces",
    "invitation_label",
    "is_save_command",
]
