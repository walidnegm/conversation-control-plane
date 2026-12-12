"""What a turn does to the open draft: the host's reading, in a closed set the kernel reads.

The kernel never reads a product's labels for a draft turn ("apply the strengtheners", "how
would I implement this"). It asks the host to read the turn at one of three depths and receives
a ``WorkTurn``:

* ``FULL`` — the whole reading of a turn on a draft that already has steps; the host may consult
  cognition.
* ``DEICTIC`` — a reading with no model hop: finite grammar, deictic phrases, prior labels.
* ``DECIDED`` — the continue meaning the turn's decision carries for the draft.

Roles:

* ``COMMIT`` — hand the draft to its successor.
* ``REFINE`` — change the draft in place.
* ``INVITE`` — invite a refinement (ask what could be better) without naming a change.
* ``REDISPLAY`` — show the draft again.
* ``NONE`` — none of these.

``structural`` marks a turn that applies a structural brief to the draft. ``affirmed`` marks a
commit the turn states itself ("built it"), which needs no finite grammar to hand off; a commit
that is only cognition's reading of open text does. ``label`` is the
host's own name for the reading, carried into telemetry only; the kernel never branches on it.
"""
from __future__ import annotations

from dataclasses import dataclass

FULL = "full"
DEICTIC = "deictic"
DECIDED = "decided"
DEPTHS: frozenset[str] = frozenset({FULL, DEICTIC, DECIDED})

COMMIT = "commit"
REFINE = "refine"
INVITE = "invite"
REDISPLAY = "redisplay"
NONE = "none"
ROLES: frozenset[str] = frozenset({COMMIT, REFINE, INVITE, REDISPLAY, NONE})


@dataclass(frozen=True)
class WorkTurn:
    """The host's reading of what a turn does to the open draft."""

    role: str = NONE
    confidence: float = 0.0
    label: str = ""
    structural: bool = False
    affirmed: bool = False


def read_turn(db, tenant_id: str, *, depth: str, query: str, messages=None, open_task=None,
              payload=None, has_draft: bool = False) -> WorkTurn:
    """The host's reading at ``depth``, with the role clipped to the closed set; never raises."""
    from conversation_control_plane.host import HOST

    try:
        turn = HOST.work.read_turn(db, tenant_id, depth=depth, query=query, messages=messages,
                                   open_task=open_task, payload=payload, has_draft=has_draft)
    except Exception:  # noqa: BLE001 — an unreadable reading claims nothing
        return WorkTurn()
    if not isinstance(turn, WorkTurn):
        return WorkTurn()
    if turn.role not in ROLES:
        return WorkTurn(label=turn.label)
    return turn
