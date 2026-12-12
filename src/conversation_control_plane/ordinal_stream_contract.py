"""When a pending pick survives a turn that is not a pick.

A list arms ``pending_question`` with the message that opened it. ``decide_turn`` may
clear a pending pick when the turn is not one, except on the same turn the list opened
(that message is never a pick) or when the pending is stale (pruned, not superseded).
A pick is finite grammar only: a bare ordinal or a typed entity ordinal; a message that
merely contains a number is a reference, and cognition owns its act.

Which list a number indexes is the host's: its ordinal streams live with the host.
"""
from __future__ import annotations

import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)


def pending_opened_on_this_turn(
    pending: Mapping[str, Any] | None,
    query: str,
) -> bool:
    """True when pending was armed with this exact user message (same-turn open).

    List detours set ``original_query`` to the list request; decide runs later
    in the same turn. That message is never a finite pick — must not supersede.
    """
    if not isinstance(pending, Mapping):
        return False
    opened = str(pending.get("original_query") or "").strip()
    now = (query or "").strip()
    return bool(opened) and opened == now


def should_supersede_pending_on_non_pick(
    pending: Mapping[str, Any] | None,
    query: str,
    *,
    db: Any | None = None,
) -> bool:
    """Whether decide_turn may clear pending when the query is not a finite pick.

    Returns False (keep) for same-turn open or stale handling elsewhere.
    """
    from conversation_control_plane.pending_question import (
        is_finite_grammar_pick,
        pending_question_is_stale,
    )

    if not isinstance(pending, Mapping) or not pending:
        return False
    if pending_question_is_stale(pending, db=db):
        return True  # caller should prune as stale, not superseded
    if is_finite_grammar_pick(query, dict(pending)):
        return False
    if pending_opened_on_this_turn(pending, query):
        return False
    return True


def ordinal_pick_is_finite_grammar(query: str) -> bool:
    """True when the utterance **is** a pick, not merely one that contains a digit.

    Three arms resolve an ordinal, and they are not equal authority:

    * ``parse_finite_grammar_pick`` — bare ``1`` / ``#1``
    * ``parse_typed_entity_pick`` — ``<noun> 1`` / ``<noun> 2``
    * ambient single-digit scan — **anything else containing one number**

    The first two are finite grammar: the whole message is the pick,
    so a leaf may claim the turn early with no classifier. The third is free
    text that happens to carry a digit, and treating it as a sole pick lets a
    **reference** outrank a stated **act** — *"i want to price the agents
    for #1"* would return the item's detail and discard the verb.

    An ordinal is *which one*, never *what to do*. When only the ambient arm
    matches, the ordinal still resolves the reference, but cognition owns the
    act (free-text meaning is never decided by a pre-decide leaf).
    """
    from conversation_control_plane.pending_question import (
        parse_finite_grammar_pick,
        parse_typed_entity_pick,
    )

    q = query or ""
    if parse_finite_grammar_pick(q) is not None:
        return True
    return parse_typed_entity_pick(q) is not None


__all__ = [
    "ordinal_pick_is_finite_grammar",
    "pending_opened_on_this_turn",
    "should_supersede_pending_on_non_pick",
]
