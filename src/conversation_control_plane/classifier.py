"""The turn's intent relative to the active task: the kernel half of perception.

``decide_turn`` asks one question of perception: *what does this turn want,
relative to the active task?* The answer is a constrained label
(:data:`INTENT_VALUES`), never free text, and it never mutates control state.

Since the one-decision boundary the answer is read off the turn's
:class:`~conversation_control_plane.turn_decision_contract.ResolvedTurnDecision`;
an exact full-message reset command is the only fast path. No model is called
here. A host's own classifier hops (draft meaning, switch replies, item
review) stay in the host.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from conversation_control_plane.reset_commands import (
    EXACT_RESET_COMMANDS as _EXACT_RESET_COMMANDS,
)

logger = logging.getLogger(__name__)

# The constrained label set. ``unclear`` is the safe fallback decide_turn treats
# as "no confident perception → keep current ownership / ask".
INTENT_VALUES = (
    "continue",   # this turn advances the active task
    "new_task",   # user started a different task; suspend/abandon the active one
    "detour",     # a side question; answer then offer resume
    "resume",     # pick a suspended task back up
    "abandon",    # explicit reset / cancel
    "handoff",    # switch to a different agent for the same intent
    "unclear",    # no confident read
)


@dataclass(frozen=True)
class IntentResult:
    """Perception output. ``intent`` is one of INTENT_VALUES; ``target_task`` is
    the agent/task it refers to when relevant (e.g. which suspended task to
    resume); ``source`` is ``llm`` | ``fast_path`` | ``fallback``."""
    intent: str
    target_task: Optional[str] = None
    task_text: Optional[str] = None
    confidence: float = 0.0
    reason: str = ""
    source: str = "llm"


#: The decision's confidence band, as the float IntentResult carries.
_DECISION_CONFIDENCE = {"high": 0.9, "medium": 0.7, "low": 0.4}


def _fast_path(query: str, active_task: Optional[dict]) -> Optional[IntentResult]:
    """Confidence-1.0 short-circuits for exact full-message commands ONLY."""
    q = (query or "").strip().lower()
    if q in _EXACT_RESET_COMMANDS:
        return IntentResult(intent="abandon", confidence=1.0,
                            reason="exact reset command", source="fast_path")
    return None


def classify_intent(
    db: Any,
    tenant_id: str,
    *,
    query: str,
    active_task: Optional[dict] = None,
    suspended_tasks: Optional[list] = None,
    messages: Optional[list] = None,
    environment: Optional[str] = None,
) -> IntentResult:
    """Classify what this turn wants relative to the active task.

    Deterministic fast-path first; otherwise a bounded LLM call. Any failure →
    ``unclear`` (decide_turn must never act on a guessed transition).

    Hop budget: when the turn's decision exists, map its act —
    never a second ``conversation_intent_classifier`` hop.
    """
    fp = _fast_path(query, active_task)
    if fp is not None:
        return fp

    # The turn's decision already names the act — never a second hop.
    try:
        from conversation_control_plane.turn_decision_contract import (
            act_role,
            get_turn_decision,
        )

        d = get_turn_decision()
        if d is not None:
            slots = dict(d.slots or {})
            if d.act in ("continue", "abandon", "resume", "handoff"):
                intent = d.act
            elif d.act == "reset":
                intent = "abandon"
            elif act_role(d.act) == "detour":
                intent = "detour"
            elif d.act == "unknown":
                intent = "unclear"
            else:
                intent = "new_task"
            return IntentResult(
                intent=intent,
                target_task=str(slots.get("target_agent") or "") or None,
                task_text=str(slots.get("task_text") or "") or None,
                confidence=_DECISION_CONFIDENCE.get(d.confidence, 0.7),
                reason=d.reason or f"decision:{d.act}",
                source="decision",
            )
    except Exception:  # noqa: BLE001
        logger.debug("turn decision intent read skipped", exc_info=True)

    _ = (db, tenant_id, query, suspended_tasks, messages, environment)
    return IntentResult(
        intent="unclear",
        source="fallback",
        reason="s7_sibling_retired",
    )


__all__ = ["INTENT_VALUES", "IntentResult", "classify_intent"]
