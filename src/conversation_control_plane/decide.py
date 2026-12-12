"""decide_turn — the deterministic entry point for conversation routing decisions.

The orchestrator is a package, not an agent.

decide_turn is **AUTHORITATIVE for dispatch**: the host calls it early in its turn (after
loading and pruning the ledger, before any dispatch), and its returned ``TurnPlan.agent``
decides who answers. The host's live route is passed in as ``live_route_intent`` — a proxy /
cross-check, NOT the authority.

It:
- consults the ledger first (active_task, suspended_tasks, pending_switch, plan) for the
  deterministic decisions (steps 1-4, 6);
- uses the LLM ``classify_intent`` only as PERCEPTION inside Step 4 (what this turn wants
  relative to the active task); the TRANSITION (suspend / switch / resume) is owned here,
  deterministically — classifier flakiness must never flip a transition;
- performs the ledger writes (begin_task, suspend_active, update_phase, resume_task, …) for
  the case it decides;
- emits ``ledger_agent_type_conflict`` when its plan disagrees with the live router (telemetry).

The algorithm below is deterministic first, classifier last, so routing is testable with the
classifier mocked, independent of the model.

NOTE: ``reason`` strings on ``TurnPlan`` are shown to whoever debugs routing — keep them
human-readable (no internal codes). decide_turn is authoritative for dispatch.
"""
from __future__ import annotations

from conversation_control_plane.agent_spec import front_door_agent as _front_door_agent
from conversation_control_plane.host import HOST as _HOST
from conversation_control_plane.agent_spec import specialist_agents as _specialist_agents
from conversation_control_plane import armed_ask as _asks
from conversation_control_plane import work_turn as _work_turn
from conversation_control_plane.turn_roles import (
    ADVANCE,
    COMMIT,
    CONTROL,
    ORDERED_STEPS,
    SAVE,
    SEED,
    finite_act as _finite_act,
    material as _material,
)
from conversation_control_plane.kind_spec import (
    KIND_REGISTRY,
    draft_payload_key,
    draft_stream,
    kind_opened_by,
    pending_ref_for,
)
import logging
from typing import Any, Optional

from conversation_control_plane.contract import (
    ActiveTask,
    PendingSwitch,
    TurnPlan,
    canonical_agent,
    ledger_kind_for_agent,
)
from conversation_control_plane.ledger import (
    get_control_state,
    propose_switch,
    begin_task,
    update_phase,
    suspend_active,
    resume_task,
    complete_task,
    _emit,
)

logger = logging.getLogger(__name__)


#: Decision confidence → the float IntentResult internals compare
#: against (same mapping the retired projection used).
_DECISION_CONFIDENCE = {"high": 0.9, "medium": 0.7, "low": 0.4}


def _relative_intent_from_decision(decision: Any) -> Any:
    """The turn's decision, read relative to the open task.

    decide_turn's internals were written against an ``IntentResult``; this is
    that shape built from the ONE decision, in decision vocabulary — not a
    second classification. ``continue`` continues; ``abandon`` / ``reset``
    abandon; ``resume`` / ``handoff`` name a target; ``unknown`` is unclear.
    Every other act is read through the decision's own ledger effect
    (``decision.ledger``, set by the boundary): ``none`` — a read-only act
    that does not move the open task — is a bounded detour; ``suspend`` /
    ``begin`` is a new stream. decide_turn writes the ledger, so it executes
    the effect the boundary decided rather than re-deriving one.
    """
    from conversation_control_plane.classifier import IntentResult

    act = str(decision.act or "")
    slots = dict(decision.slots or {})
    if act == "continue":
        intent = "continue"
    elif act in ("abandon", "reset"):
        intent = "abandon"
    elif act in ("resume", "handoff"):
        intent = act
    elif act == "unknown":
        intent = "unclear"
    elif str(getattr(decision, "ledger", "") or "none") == "none":
        intent = "detour"
    else:
        intent = "new_task"
    return IntentResult(
        intent=intent,
        target_task=(slots.get("target_agent") or None) if act in ("resume", "handoff") else None,
        task_text=(slots.get("task_text") or None) if act in ("resume", "handoff") else None,
        confidence=_DECISION_CONFIDENCE.get(str(decision.confidence or ""), 0.7),
        reason=decision.reason or f"decision:{act}",
        source="decision",
    )


def _perceive_relative_intent(
    db: Any,
    tenant_id: str,
    *,
    query: str,
    active_task: Optional[dict] = None,
    suspended_tasks: Optional[list] = None,
    messages: Optional[list] = None,
) -> Any:
    """Relative task perception for decide_turn.

    When the turn has its one decision, perception IS that decision —
    no text fast path, no second classifier. Without a decision (a direct
    caller outside a chat turn) the classifier's fast path, then the bounded
    classifier, perceive it as before.
    """
    classify_intent = _HOST.perception.classify_intent
    _fast_path = _HOST.perception.fast_path
    from conversation_control_plane.turn_decision_contract import (
        get_turn_decision,
    )

    decision = get_turn_decision()
    if decision is not None:
        return _relative_intent_from_decision(decision)
    fp = _fast_path(query, active_task)
    if fp is not None:
        return fp
    return classify_intent(
        db, tenant_id, query=query,
        active_task=active_task, suspended_tasks=suspended_tasks,
        messages=messages,
    )


def decide_turn(
    *,
    db: Any,
    tenant_id: str,
    conversation_id: Optional[str],
    query: str,
    context: Optional[dict],
    live_route_intent: str,           # the current _route.intent from classify_intent_route
    live_route_layer: str,
    pending_switch_from_context: Optional[dict] = None,
    prior_agent_type: Optional[str] = None,
    messages: Optional[list] = None,
) -> TurnPlan:
    """decide_turn — the AUTHORITATIVE control-plane dispatch decision.

    Returns the TurnPlan that drives dispatch. Always writes the ledger state
    (active_task / pending_switch / suspended) via the ledger single-writer
    API and emits `ledger_agent_type_conflict` (with rich reason) when its
    plan disagrees with what the live router said (telemetry).

    Deterministic first, classifier
    last). `live_route_intent` / `live_route_layer` carry the router's
    classification as an input signal.

    The ledger transitions this calls now WRITE
    THROUGH to the conversations.agent_type summary column — the ledger's
    active_task.agent is the single authority and the column is its
    denormalized summary.

    What the turn IS comes from its one ``ResolvedTurnDecision``
    (``get_turn_decision()``), read here in decision vocabulary. The legacy
    ``unified_signal`` / ``live_route`` / draft-request parameters
    (a projection of that decision) are gone. With no decision (a direct
    caller outside a chat turn) every decision read below is empty and the
    ledger-only path runs as before.
    """
    def _canonical(a: str) -> str:
        return canonical_agent(a) or a  # single source (contract.canonical_agent)

    # ─── The turn's one decision ───
    from conversation_control_plane.turn_decision_contract import (
        get_turn_decision,
    )

    _decision = get_turn_decision()
    _act = str(_decision.act or "") if _decision is not None else ""
    _slots: dict[str, Any] = dict(_decision.slots or {}) if _decision is not None else {}
    _router_evidence: dict[str, Any] = (
        dict(next((e for e in (_decision.evidence or ()) if e.get("from") == "router"), {}))
        if _decision is not None
        else {}
    )
    _continue_meaning = (
        str(_slots.get("continue_meaning") or "advance") if _act == "continue" else ""
    )
    from conversation_control_plane.turn_decision_contract import act_role as _act_role
    from conversation_control_plane.turn_decision_contract import decision_topic as _decision_topic

    _role = _act_role(_act)
    #: The draft acts (turn what was described into new work / start from an example).
    _draft_act = _role in ("draft", "example")

    def _armed(moment: str) -> "_asks.ArmedAsk | None":
        """The ask the host armed that owns this turn at ``moment`` (read at call time)."""
        try:
            ask = _HOST.asks.armed(
                moment,
                context=context if isinstance(context, dict) else {},
                history=messages,
                query=query,
                active_task=current_active if isinstance(current_active, dict) else None,
                db=db,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
            )
        except Exception:  # noqa: BLE001 — an ask read never breaks a turn
            logger.debug("armed ask read failed at %s", moment, exc_info=True)
            return None
        return ask if isinstance(ask, _asks.ArmedAsk) else None

    live_route_intent = _canonical(live_route_intent)
    q = (query or "").strip().lower()

    if not conversation_id:
        return TurnPlan(agent=live_route_intent or _front_door_agent(), mode="fresh",
                        reason="no conversation_id")

    control = get_control_state(db, tenant_id, conversation_id)
    current_active = control.get("active_task")

    # ─── A TASK WHOSE WORK GOT DONE ELSEWHERE DOES NOT STEER THE TURN ───
    #
    # An active_task's completion condition usually lives in ANOTHER TABLE,
    # and `complete_task` is only ever called by the flow that owns the task.
    # Satisfy the condition out of band — a card save, a canvas edit, a second
    # tab — and the task never finds out. It has no TTL either, unlike
    # pending_switch and suspended_tasks, so nothing else will ever retire it.
    #
    # A setup task can sit waiting for hours, across a change of subject,
    # asking for a value the user already supplied through another surface:
    # the task holds the pre-answer copy while the record it reads is complete.
    #
    # THIS IS LAYER 2 OF THREE, and only a backstop. Mutation-time
    # reconciliation (layer 1) is what prevents the divergence; the sweeper
    # (layer 3) is what catches tasks nobody ever comes back to. Read-time
    # repair alone fixes a stuck task only when someone returns to it — an
    # abandoned conversation would stay in_progress forever.
    #
    # Checked here because this is the single read point: reconcile once,
    # before anything downstream can act on a task that is already done.
    # Conservative by construction — a kind with no predicate, a missing
    # reference or any exception leaves the task exactly as it is.
    #
    # LIVENESS ONLY. This establishes that the obligation still exists. It
    # does NOT establish that a live task is entitled to steer THIS turn —
    # that is a separate invariant and is not decided here.
    if isinstance(current_active, dict):
        from conversation_control_plane.task_completion_predicates import (
            obligation_discharged,
        )

        _done, _why = obligation_discharged(db, tenant_id, current_active)
        if _done:
            logger.info(
                "active_task %s (%s) satisfied out of band — closing: %s",
                current_active.get("task_id"), current_active.get("kind"), _why,
            )
            try:
                complete_task(
                    db, tenant_id, conversation_id,
                    agent=current_active.get("agent") or _front_door_agent(),
                    reason="satisfied",
                    # Layer 2 runs MID-TURN and does not commit — the turn
                    # owns that, exactly as the `superseded` close below
                    # does. Committing here would commit whatever else the
                    # turn has pending.
                    trigger="read_reconciliation",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )
            except Exception:  # noqa: BLE001 — never break a turn on cleanup
                logger.debug("could not close satisfied task", exc_info=True)
            else:
                current_active = None
                control = get_control_state(db, tenant_id, conversation_id)

    current_pending = control.get("pending_switch") or pending_switch_from_context
    suspended = control.get("suspended_tasks") or []
    current_plan = control.get("plan")

    # A decision act, or a continue meaning, that opens a kind the host declared: continue it
    # when it is open; otherwise supersede the open task and begin it at its open phase.
    _opened = kind_opened_by(_act, _continue_meaning)
    if _opened is not None:
        # The kind's declared owner answers it; a kind with no owner is the front door's.
        _opened_owner = _opened.owner_agent or _front_door_agent()
        if (
            isinstance(current_active, dict)
            and current_active.get("kind") == _opened.kind
        ):
            active_task_obj = ActiveTask(**{
                k: v for k, v in current_active.items()
                if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")
            })
            return TurnPlan(
                agent=_opened_owner,
                mode="continue",
                task=active_task_obj,
                reason=f"{_opened.kind} sole-continue (active_task.kind={_opened.kind})",
            )
        if current_active:
            try:
                complete_task(
                    db,
                    tenant_id,
                    conversation_id,
                    agent=current_active.get("agent") or _front_door_agent(),
                    reason="superseded",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )
            except Exception:  # noqa: BLE001
                logger.debug("decide_turn: best-effort step skipped", exc_info=True)
        try:
            begin_task(
                db,
                tenant_id,
                conversation_id,
                agent=_opened_owner,
                kind=_opened.kind,
                phase=_opened.open_phase,
                awaiting="in_progress",
                payload={"phase": _opened.open_phase},
            )
        except Exception:  # noqa: BLE001
            logger.debug("decide_turn: best-effort step skipped", exc_info=True)
        return TurnPlan(
            agent=_opened_owner,
            mode="answer",
            reason=f"decision {_act} — opened {_opened.kind} task",
        )

    # Discovery is demoted to a ledger task.
    # The decision's orient (its focus) / choose_path (intent_clarify) acts name
    # a front-door kind; here we open a discovery task owned by the front door
    # instead of letting an early caller short-circuit with an answer. This makes
    # "what do we have set up" a resumable task that consults the live ledger.
    from conversation_control_plane.delivery_order_contract import (
        is_front_door_detour_kind,
    )

    if _role == "orient":
        dk = _decision_topic(_act, _slots).strip().lower()
    elif _act == "choose_path":
        dk = "intent_clarify"
    else:
        dk = "none"
    if dk != "none" and is_front_door_detour_kind(dk):
        # An armed ask owns free text (e.g. a project name it asked for): discovery must not
        # supersede it.
        _disc_ask = _armed(_asks.DISCOVERY_DETOUR)
        if _disc_ask is not None:
            if current_active:
                active_task_obj = ActiveTask(**{
                    k: v for k, v in current_active.items()
                    if k in (
                        "agent", "phase", "awaiting", "pending_ref", "kind", "payload",
                    )
                })
                return TurnPlan(
                    agent=_canonical(current_active.get("agent") or _disc_ask.agent),
                    mode="resume",
                    task=active_task_obj,
                    reason=f"{_disc_ask.label} — suppress discovery detour ({dk})",
                )
            return TurnPlan(
                agent=_disc_ask.agent,
                mode="new",
                reason=f"{_disc_ask.label} — suppress discovery ({dk})",
            )
        # A live concept thread the user is NARROWING is
        # not a detour. that verdict is the decided ``continue`` act, and
        # a decided continue never reaches this block (only orient /
        # choose_path name a front-door kind). The branch that weighed a
        # discovery label against a continuation label on one turn was a
        # second decider over two fields of one projection — deleted.
        active_task_obj = None
        if current_active:
            active_task_obj = ActiveTask(**{
                k: v for k, v in current_active.items()
                if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")
            })
        # A ``begin_task(kind="discovery")`` stood here from 07-05
        # (bbb7797ed) and never ran — it passed ``task_text``, which
        # begin_task does not accept, and a bare except swallowed the
        # TypeError. Deleted rather than repaired: the decision owns the
        # ledger effect, and for orient / choose_path that effect is
        # "none" — a read-only detour. Opening a task here would be a second
        # authority over the ledger, and every flow since was built without it.
        return TurnPlan(
            agent=_front_door_agent(),
            mode="discovery" if not current_active else "detour",
            task=active_task_obj,
            reason=(
                f"discovery ({dk}) — read-only, no ledger task"
                if not current_active
                else f"discovery detour ({dk}) supersedes active task"
            ),
            discovery_kind=dk,
        )

    # An active multi-task orchestrator plan takes precedence for routing.
    # If there is a persisted plan with pending/executing work, return a plan-directed
    # TurnPlan so the host can run the plan instead of a single agent.
    # This is the hook for plan-aware resume and continuation across turns.
    if current_plan:
        tasks = current_plan.get("tasks") or []
        if any(
            isinstance(t, dict) and t.get("status") in (None, "pending", "executing")
            for t in tasks
        ):
            plan = TurnPlan(
                agent=_front_door_agent(),  # orchestrator cognition layer will be engaged by caller when mode=="plan"
                mode="plan",
                reason="active plan with unfinished tasks; orchestrate delegation / resume / repair",
            )
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent, live_route_layer,
                                "active orchestrator plan present")
            return plan

    # --- Step 1: command layer ---
    # EXACT, unambiguous discard commands only — deterministic full-message matches,
    # not NL cognition. "start over" is intentionally NOT here: it is context-dependent
    # (restart THIS task vs begin something NEW), so the LLM classifier must own it, not
    # a wordlist inside the control plane. Mirrors the same removal from
    # classifier._EXACT_RESET_COMMANDS (commit 27f8a927) — this was the duplicate that
    # still hard-mapped "start over" -> abandon and defeated that fix.
    from conversation_control_plane.reset_commands import is_exact_reset_command

    if is_exact_reset_command(q):
        if control.get("pending_question"):
            from conversation_control_plane.ledger import clear_pending_question

            clear_pending_question(
                db, tenant_id, conversation_id, reason="user_reset",
            )
        # COMPLETE ≠ ABANDON: exact reset clears active ownership via abandon
        # (distinct journal event type — not the success complete path).
        if isinstance(current_active, dict) and current_active:
            try:
                _agent = str(current_active.get("agent") or _front_door_agent())
                complete_task(
                    db,
                    tenant_id,
                    conversation_id,
                    agent=_agent,
                    reason="abandon",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )
            except Exception:  # noqa: BLE001 — never block command ack on journal glitch
                logger.debug("reset abandon complete_task failed", exc_info=True)
        plan = TurnPlan(
            agent=_front_door_agent(),
            mode="command",
            reason="Reset command — abandon",
        )
        _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent, live_route_layer, "command")
        return plan

    # --- Step 2/3: confirmed_intent and pending_switch reply (server state + the decision) ---
    # These must be resolved from *server* pending_switch state (not just FE field).
    # The decision's continue meaning accept_switch / decline_switch answers
    # the pending card. A new question is not an answer to it.
    if current_pending:
        if _continue_meaning in ("accept_switch", "decline_switch"):
            plan = TurnPlan(
                agent=_canonical(current_pending.get("to_agent", live_route_intent)),
                mode="switch_confirm",
                reason="Pending agent switch awaiting confirmation",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, "pending_switch reply",
            )
            return plan
        current_pending = None

    # --- Step 2.5: ledger-tracked pending_question ---
    # A detour pick-list owns the next finite-grammar reply, so a sticky task
    # cannot intercept a bare "2".
    current_pending_q = control.get("pending_question")
    if current_pending_q:
        from conversation_control_plane.pending_question import (
            is_finite_grammar_pick as _is_finite_pick,
            pending_question_is_stale as _pending_q_stale,
        )
        from conversation_control_plane.ledger import clear_pending_question

        if _pending_q_stale(current_pending_q, db=db):
            clear_pending_question(
                db, tenant_id, conversation_id, reason="stale_prune",
            )
        elif _is_finite_pick(query, current_pending_q):
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="pending_question",
                reason="pending_question numeric pick",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, "pending_question pick",
            )
            return plan
        else:
            # Systemic: ordinal_stream_contract owns same-turn open vs supersede.
            from conversation_control_plane.ordinal_stream_contract import (
                should_supersede_pending_on_non_pick as _should_super_pq,
            )

            if _should_super_pq(current_pending_q, query, db=db):
                clear_pending_question(
                    db, tenant_id, conversation_id, reason="superseded",
                )

    # --- Step 2.75: referential artifact binding ---
    # When the host holds an open artifact, a short referential reply binds to it
    # BEFORE the generic active-task continue or a stale committer session can read
    # the bare text as new material. The binding is the host's (work.bind_reference).
    try:
        _ref_plan = _HOST.work.bind_reference(
            db, tenant_id, conversation_id, query=query, control=control, messages=messages,
        )
        if _ref_plan is not None:
            plan = _ref_plan
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, "referential artifact binding",
            )
            return plan
    except Exception:  # noqa: BLE001 — referential binding must never explode routing
        logger.debug("referential artifact binding skipped", exc_info=True)

    # --- Step 2b: FE confirmed_switch (surface-action / clarification card) ---
    # A button click with confirmed_intent is deterministic — it must override active_task
    # stickiness. Without this, Step 4's active_task continue wins over the live router's
    # confirmed target (a card button for one agent answered by another).
    if live_route_layer == "confirmed_switch" and live_route_intent:
        target = live_route_intent
        active_agent = _canonical((current_active or {}).get("agent", "")) if current_active else None
        if active_agent and active_agent != target:
            suspend_active(db, tenant_id, conversation_id, reason="confirmed_switch")
        if not current_active or active_agent != target:
            _target_kind = ledger_kind_for_agent(target)
            begin_task(
                db, tenant_id, conversation_id, agent=target,
                phase="active", awaiting="in_progress",
                kind=_target_kind,
                pending_ref=f"{target}:{conversation_id}",
            )
            task_obj = ActiveTask(
                agent=target, phase="active", awaiting="in_progress",
                kind=_target_kind,
            )
        else:
            task_obj = ActiveTask(**{k: v for k, v in current_active.items()
                                     if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")})
        plan = TurnPlan(
            agent=target,
            mode="active_task",
            task=task_obj,
            reason=f"confirmed_switch to {target}",
        )
        _maybe_log_conflict(
            db, tenant_id, conversation_id, plan, live_route_intent, live_route_layer,
            "confirmed_switch",
        )
        return plan

    _active_kind = (current_active or {}).get("kind")
    # The host's draft stream: the draft kind, the kind its work commits to, and the agent that
    # commits it. Each comparison is false when the host declares no stream.
    _DRAFT, _SUCC, _COMMITTER = draft_stream()

    def _is_draft(k: object) -> bool:
        return bool(_DRAFT) and k == _DRAFT

    def _is_succ(k: object) -> bool:
        return bool(_SUCC) and k == _SUCC

    def _is_committer(a: object) -> bool:
        return bool(_COMMITTER) and a == _COMMITTER


    # --- Step 3.4: a kind the front door hosts and perceived intent decides ---
    _active_spec = (
        KIND_REGISTRY.get(_active_kind) if isinstance(_active_kind, str) and _active_kind else None
    )
    if _active_spec is not None and _active_spec.perceived_continuation:
        active_task_obj = ActiveTask(**{
            k: v for k, v in current_active.items()
            if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")
        })
        perceived = None
        intent = None
        intent_source = "heuristic"
        try:
            perceived = _perceive_relative_intent(
                db, tenant_id, query=query,
                active_task=current_active, suspended_tasks=suspended,
                messages=messages,
            )
            intent, intent_source = perceived.intent, perceived.source
        except Exception:  # noqa: BLE001 — perception must never explode routing
            logger.debug(
                "%s classifier failed → continue", _active_kind,
                exc_info=True,
            )

        if intent == "abandon":
            complete_task(
                db, tenant_id, conversation_id, agent=_front_door_agent(),
                reason="abandon",
                task_id=(
                    current_active.get("task_id")
                    if isinstance(current_active.get("task_id"), str)
                    else None
                ),
            )
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="command",
                reason=f"{_active_kind} abandoned ({intent_source})",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, f"{_active_kind} abandoned",
            )
            return plan

        _detour_conf = float(getattr(perceived, "confidence", 0.0) or 0.0)
        if intent == "detour" and _detour_conf >= 0.5:
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="detour",
                task=active_task_obj,
                reason=f"{_active_kind} detour ({intent_source})",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, f"{_active_kind} detour",
            )
            return plan

        if intent != "new_task":
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="active_task",
                task=active_task_obj,
                reason=f"{_active_kind.replace('_', ' ')} in progress",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, f"{_active_kind} continue",
            )
            return plan
        # new_task: fall through to sticky-kind Switch/Stay.

    # An armed ask that takes over owns the next turn (open-leaf arming): its answer is
    # grammar for that ask, not a greenfield draft request. Supersede an open draft and
    # continue the ask's own task.
    try:
        _pre_ask = _armed(_asks.BEFORE_DRAFT)
        if _pre_ask is not None and _pre_ask.takes_over:
            _pre_active = current_active if isinstance(current_active, dict) else {}
            _pre_kind = str(_pre_active.get("kind") or "").strip()
            if _is_draft(_pre_kind):
                complete_task(
                    db, tenant_id, conversation_id, agent=_front_door_agent(),
                    reason="superseded",
                    task_id=(
                        _pre_active.get("task_id")
                        if isinstance(_pre_active.get("task_id"), str)
                        else None
                    ),
                )
            if _pre_kind != _pre_ask.kind:
                begin_task(
                    db, tenant_id, conversation_id,
                    agent=_pre_ask.agent,
                    phase=_pre_ask.phase,
                    awaiting=_pre_ask.awaiting,
                    kind=_pre_ask.kind,
                    pending_ref=pending_ref_for(_pre_ask.kind, conversation_id),
                )
            plan = TurnPlan(
                agent=_pre_ask.agent,
                mode="continue",
                task=ActiveTask(
                    agent=_pre_ask.agent,
                    phase=_pre_ask.phase,
                    awaiting=_pre_ask.awaiting,
                    kind=_pre_ask.kind,
                    pending_ref=pending_ref_for(_pre_ask.kind, conversation_id),
                ),
                reason=f"{_pre_ask.label} — continue its task (not greenfield {_DRAFT})",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, f"{_pre_ask.label} continue",
            )
            return plan
    except Exception:  # noqa: BLE001
        logger.debug("armed ask before the draft step skipped", exc_info=True)

    # --- Step 3.5: the declared draft stream ---
    # A draft act opens the host's draft kind (``draft_stream()``). While it is open,
    # the draft task OWNS refinement turns: "make these two steps parallel" is a draft
    # edit, not a fresh extraction. Only a perceived handoff to the committer releases it.
    #
    # A false open under an identity pin left a sticky draft that answered the next
    # turn with the wrong question. Shared helper.
    if _is_draft(_active_kind) and current_active:
        try:
            from conversation_control_plane.pin_reentry_open_contract import (
                should_collapse_hollow_sticky_drafting as _collapse_hollow_draft,
            )

            if _collapse_hollow_draft(
                active_task=current_active,
                context=context if isinstance(context, dict) else {},
                query=query,
            ):
                complete_task(
                    db,
                    tenant_id,
                    conversation_id,
                    agent=str(current_active.get("agent") or _front_door_agent()),
                    reason="superseded",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )
                logger.info(
                    "collapsed hollow sticky drafting under pin "
                    "(class post_complete_pin_greenfield_drafting) conv=%s",
                    conversation_id,
                )
                current_active = None
                _active_kind = ""
        except Exception:  # noqa: BLE001
            logger.debug("sticky %s pin collapse skipped", _DRAFT, exc_info=True)

    if _is_draft(_active_kind):
        active_task_obj = ActiveTask(**{k: v for k, v in current_active.items()
                                        if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")})
        _draft_payload = (current_active or {}).get("payload") or {}
        _carried_draft = _draft_payload.get("draft")
        intent: str | None = None
        target = ""
        confidence = 0.0
        intent_source = "heuristic"
        _force_drafting_refine = False
        # A "draft with assumptions" chip (or an armed chat-first sketch) continues
        # the draft. It is never a handoff that sends the chip to the committer as
        # material, and never a fresh-topic supersede that stores the chip as the topic.
        try:
            if ADVANCE in _finite_act(
                query, payload=_draft_payload if isinstance(_draft_payload, dict) else None,
            ):
                _force_drafting_refine = True
                intent = "continue"
                target = ""
                confidence = 1.0
                intent_source = "content_strength_advance_sole_continue"
        except Exception:  # noqa: BLE001
            logger.debug("content strength advance sole-continue skip", exc_info=True)
        if isinstance(_carried_draft, dict) and _carried_draft.get("steps"):
            try:
                _full = _work_turn.read_turn(
                    db,
                    tenant_id,
                    depth=_work_turn.FULL,
                    query=query,
                    messages=messages,
                    open_task=current_active,
                    payload=_draft_payload,
                    has_draft=True,
                )
                if _full.role == _work_turn.COMMIT and _full.confidence >= 0.5:
                    intent = "handoff"
                    target = _COMMITTER
                    confidence = _full.confidence
                elif _full.role == _work_turn.REFINE and _full.confidence >= 0.5:
                    # Stay on the draft (an improvement or a free-text refinement)
                    intent = "continue"
                    confidence = _full.confidence
                    intent_source = f"{_DRAFT}_{_full.label or _full.role}"
                    _force_drafting_refine = True
            except Exception:  # noqa: BLE001
                logger.debug(
                    "%s interpret fast-path skipped", _DRAFT, exc_info=True,
                )

        # This override re-classified the turn (improvement act,
        # strengtheners, interpret-command text) and forced continue/refine
        # over cognition. When the turn has its one decision, continue vs
        # anything else was ruled at the boundary; this runs only without one.
        if _decision is None:
            # Improvement cognition / deictic apply must not hand off even if
            # relative-intent later labels handoff/new_task by mistake.
            try:
                _pl_dec = _draft_payload if isinstance(_draft_payload, dict) else None
                # No model hop: the full reading above is preferred; this still protects
                # a deictic apply or free refine that the full reading labelled handoff.
                _act_dec = _work_turn.read_turn(
                    db,
                    tenant_id,
                    depth=_work_turn.DEICTIC,
                    query=query,
                    messages=messages,
                    open_task=current_active,
                    payload=_pl_dec,
                )
                # The concept-detour / named-new-process guards read
                # labels only a decided turn carries; this branch runs only
                # without a decision, so they could never be true — deleted
                # (the boundary decides draft_work vs continue).
                if _act_dec.structural or _act_dec.role in (_work_turn.REFINE, _work_turn.INVITE):
                    _force_drafting_refine = True
                    intent = "continue"
                    target = ""
                    intent_source = (
                        f"improvement_{_act_dec.label}"
                        if _act_dec.confidence >= 0.5
                        else "apply_structural_strengtheners"
                    )
                    confidence = max(float(confidence or 0.0), 0.9)
                # draft_improve_to_ir: open NL labeled handoff without finite interpret
                if intent == "handoff" and not _force_drafting_refine:
                    try:
                        if COMMIT not in _finite_act(query):
                            _force_drafting_refine = True
                            intent = "continue"
                            target = ""
                            intent_source = "draft_improve_to_ir_seal"
                            confidence = max(float(confidence or 0.0), 0.9)
                    except Exception:  # noqa: BLE001
                        logger.debug("decide_turn: best-effort step skipped", exc_info=True)
            except Exception:  # noqa: BLE001
                logger.debug("decide_turn: best-effort step skipped", exc_info=True)

        perceived = None
        # Do not let relative-intent steal apply-strengtheners / forced refine
        # into handoff.
        if intent != "handoff" and not _force_drafting_refine:
            try:
                perceived = _perceive_relative_intent(
                    db, tenant_id, query=query,
                    active_task=current_active, suspended_tasks=suspended,
                    messages=messages,
                )
            except Exception:  # noqa: BLE001 — perception must never explode routing
                logger.debug("%s intent classifier failed → keep %s", _DRAFT, _DRAFT, exc_info=True)

            intent = getattr(perceived, "intent", None)
            target = _canonical(getattr(perceived, "target_task", "") or "")
            confidence = float(getattr(perceived, "confidence", 0.0) or 0.0)
            intent_source = str(getattr(perceived, "source", None) or "heuristic")

        if intent == "abandon":
            complete_task(
                db, tenant_id, conversation_id, agent=_front_door_agent(),
                reason="abandon",
                task_id=(
                    current_active.get("task_id")
                    if isinstance(current_active.get("task_id"), str)
                    else None
                ),
            )
            plan = TurnPlan(agent=_front_door_agent(), mode="command", task=active_task_obj,
                            reason=f"{_DRAFT} task abandoned")
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, f"{_DRAFT} task abandoned")
            return plan

        # Respect new_task from the decision (or a
        # draft act for a substantial query). A new topic while a stale draft on a
        # different topic is open must NOT continue as "refine". Complete the prior
        # draft and open a fresh one so the turn produces a new draft, not an update.
        q = (query or "").strip()
        _fork_reply_in_progress = _HOST.work.answers_open_fork

        _has_carried_draft_steps = (
            isinstance(_carried_draft, dict) and bool(_carried_draft.get("steps"))
        )
        _process_seed = False
        _process_seed = SEED in _material(q)
        _fresh_drafting_domain = (
            (intent == "new_task" or (_draft_act and len(q) > 10))
            and not _fork_reply_in_progress(_draft_payload, q)
            and not _has_carried_draft_steps
            # Clarity advance / invent chip is not a new process domain.
            and not _force_drafting_refine
            # Submitted material is extracted, not forked into an empty draft.
            and not _process_seed
        )
        # Never park finite control chips as domain authority.
        if CONTROL in _finite_act(q):
            _fresh_drafting_domain = False
        if _fresh_drafting_domain:
            # Pin re-entry: do not supersede into a greenfield draft
            # when an identity pin is present unless cognition marks
            # new_process (see pin_reentry_open_contract).
            from conversation_control_plane.pin_reentry_open_contract import (
                may_begin_greenfield_drafting as _may_draft,
            )

            if not _may_draft(context=context, query=q):
                # Stay on the current draft (do not fork a greenfield one)
                pass
            else:
                complete_task(
                    db, tenant_id, conversation_id, agent=_front_door_agent(),
                    reason="superseded",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )

                # Domain is model-owned (intake assessor) — never free-text query
                # as Domain: authority (chip "draft with assumptions" burned here).
                _fresh_payload: dict[str, Any] = {"draft": None}
                if draft_payload_key("topic"):
                    _fresh_payload[draft_payload_key("topic")] = None
                task = begin_task(
                    db, tenant_id, conversation_id, agent=_front_door_agent(), kind=_DRAFT,
                    phase="awaiting_details",
                    pending_ref=pending_ref_for(_DRAFT, conversation_id),
                    payload=_fresh_payload,
                )
                if isinstance(task, dict):
                    task_obj = ActiveTask(**{k: v for k, v in task.items()
                                             if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")})
                else:
                    task_obj = ActiveTask(
                        agent=_front_door_agent(), phase="awaiting_details", kind=_DRAFT,
                        payload=dict(_fresh_payload),
                    )
                plan = TurnPlan(agent=_front_door_agent(), mode=_DRAFT, task=task_obj,
                                reason=f"fresh {_DRAFT} task (new_task or draft act while prior {_DRAFT} active)")
                _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                    live_route_layer, f"fresh {_DRAFT} after a new topic")
                return plan
        # Anything cognition did not mark "new_task" falls through to the handling below.

        if (
            intent == "handoff"
            and _is_committer(target)
            and confidence >= 0.5
            and not _force_drafting_refine
        ):
            _handoff_payload: dict[str, Any] = {}
            if isinstance(_carried_draft, dict) and _carried_draft.get("steps"):
                _handoff_payload = {"draft_handoff": _carried_draft}
                if draft_payload_key("topic"):
                    _handoff_payload[draft_payload_key("topic")] = _draft_payload.get(draft_payload_key("topic"))
            complete_task(
                db, tenant_id, conversation_id, agent=_front_door_agent(),
                reason="superseded",
                task_id=(
                    current_active.get("task_id")
                    if isinstance(current_active.get("task_id"), str)
                    else None
                ),
            )
            # Unified handoff
            from conversation_control_plane.ledger import handoff as _unified_handoff
            _unified_handoff(
                db, tenant_id, conversation_id,
                target_agent=_COMMITTER,
                task_text="in_progress",
                reason=f"{_DRAFT} handoff",
            )
            plan = TurnPlan(
                agent=_COMMITTER, mode="active_task",
                task=ActiveTask(
                    agent=_COMMITTER, phase="active",
                    awaiting="in_progress",
                    kind=_SUCC,
                    payload=_handoff_payload or None,
                ),
                reason=f"{_DRAFT} task handed off to {_COMMITTER}",
            )
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, f"{_DRAFT} handoff")
            return plan

        # Finite acts on an open draft (interpret, save) must NEVER become a draft
        # detour (a bare "interpret" otherwise re-drafts forever).
        # With a decision, interpret/save is its continue meaning
        # (the draft turn reading, handled above) — not a re-read of the text.
        _interpret_or_save = False
        try:
            from conversation_control_plane.turn_decision_contract import (
                get_turn_decision as _get_decision_ig,
            )

            if _get_decision_ig() is None:
                _q_gate = (query or "").strip()
                _interpret_or_save = COMMIT in _finite_act(_q_gate)
        except Exception:  # noqa: BLE001
            _interpret_or_save = False

        if _interpret_or_save and intent != "handoff":
            # Re-try the handoff when the draft has steps; otherwise stay on the draft
            # so the host's interpreter can refuse or hand off — not detour.
            if isinstance(_carried_draft, dict) and _carried_draft.get("steps"):
                intent = "handoff"
                target = _COMMITTER
                confidence = max(float(confidence or 0.0), 0.9)
                intent_source = f"{_DRAFT}_interpret_finite_grammar"
            else:
                plan = TurnPlan(
                    agent=_front_door_agent(),
                    mode=_DRAFT,
                    task=active_task_obj,
                    reason="drafting interpret/save gate (no detour; material check in bot0)",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, f"{_DRAFT} interpret gate",
                )
                return plan

        # Re-enter handoff after finite-grammar upgrade.
        if intent == "handoff" and _is_committer(target) and confidence >= 0.5:
            _handoff_payload2: dict[str, Any] = {}
            if isinstance(_carried_draft, dict) and _carried_draft.get("steps"):
                _handoff_payload2 = {"draft_handoff": _carried_draft}
                if draft_payload_key("topic"):
                    _handoff_payload2[draft_payload_key("topic")] = _draft_payload.get(draft_payload_key("topic"))
            if _handoff_payload2:
                complete_task(
                    db, tenant_id, conversation_id, agent=_front_door_agent(),
                    reason="superseded",
                    task_id=(
                        current_active.get("task_id")
                        if isinstance(current_active.get("task_id"), str)
                        else None
                    ),
                )
                from conversation_control_plane.ledger import (
                    handoff as _unified_handoff2,
                )

                _unified_handoff2(
                    db, tenant_id, conversation_id,
                    target_agent=_COMMITTER,
                    task_text="in_progress",
                    reason=f"{_DRAFT} handoff",
                )
                plan = TurnPlan(
                    agent=_COMMITTER, mode="active_task",
                    task=ActiveTask(
                        agent=_COMMITTER, phase="active",
                        awaiting="in_progress",
                        kind=_SUCC,
                        payload=_handoff_payload2 or None,
                    ),
                    reason=f"{_DRAFT} task handed off to {_COMMITTER}",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, f"{_DRAFT} handoff",
                )
                return plan

        # A catalog browse mid-draft yields the draft owner (a detour).
        try:
            from conversation_control_plane.turn_decision_contract import (
                get_turn_decision as _get_decision_rk,
            )
            from conversation_control_plane.turn_roles import DETOUR

            # With a decision, a detour request is its own act — not a text
            # reading inside decide_turn.
            if _get_decision_rk() is None and DETOUR in _finite_act(query):
                plan = TurnPlan(
                    agent=_front_door_agent(),
                    mode="detour",
                    task=active_task_obj,
                    reason=f"{_DRAFT} detour (host detour request)",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, f"{_DRAFT} host detour",
                )
                return plan
        except Exception:  # noqa: BLE001
            logger.debug("%s host detour skipped", _DRAFT, exc_info=True)

        # **Cognition decides this is a concept question; retrieval never did.**
        #
        # A retrieval backstop used to turn a labelled concept question into a
        # draft detour when relative intent had not already said detour.
        # Retrieval grounds essentially anything — a one-line question, a real
        # concept question and a long pasted description alike — so it was gated
        # on cognition's concept label (otherwise material pasted at
        # ``awaiting: intake`` becomes a concept detour).
        #
        # The decided ``explain`` act IS that label, and it is read-only,
        # so its ledger effect is ``none`` and relative intent is already
        # ``detour`` above. The backstop could only fire when the decision had
        # NOT said detour — i.e. it re-read a turn the boundary decided. Second
        # decider; deleted. Prose intake (not an explain act) stays intake.

        # Material submitted on an open draft is the work, not a concept detour
        # and not a prose draft. Hand off to the committer so extraction runs.
        # Salvage is for UNNAMED turns (cognition missed the flag). A named
        # act the open kind does not own is a detour.
        if not _force_drafting_refine:
            try:
                from conversation_control_plane.pre_decide_owner_contract import (
                    named_acts_are_foreign_to_task_kind as _named_foreign_draft,
                )

                if _named_foreign_draft(
                    str(current_active.get("kind") or _DRAFT),
                ):
                    pass
                elif SEED in _material(query or ""):
                    complete_task(
                        db, tenant_id, conversation_id, agent=_front_door_agent(),
                        reason="superseded",
                        task_id=(
                            current_active.get("task_id")
                            if isinstance(current_active.get("task_id"), str)
                            else None
                        ),
                    )
                    from conversation_control_plane.ledger import (
                        handoff as _proc_handoff,
                    )

                    _proc_handoff(
                        db, tenant_id, conversation_id,
                        target_agent=_COMMITTER,
                        task_text="in_progress",
                        reason=f"process body on {_DRAFT}",
                    )
                    plan = TurnPlan(
                        agent=_COMMITTER,
                        mode="active_task",
                        task=ActiveTask(
                            agent=_COMMITTER,
                            phase="active",
                            awaiting="in_progress",
                            kind=_SUCC,
                        ),
                        reason=(
                            f"process body on {_DRAFT} — {_COMMITTER} owns extract "
                            f"({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan,
                        live_route_intent, live_route_layer,
                        f"process body {_DRAFT} handoff",
                    )
                    return plan
            except Exception:  # noqa: BLE001
                logger.debug(
                    "process-body %s handoff skipped", _DRAFT, exc_info=True,
                )

        _detour_conf = float(confidence or 0.0)
        if intent == "detour" and _detour_conf >= 0.5:
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="detour",
                task=active_task_obj,
                reason=f"{_DRAFT} detour ({intent_source})",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, f"{_DRAFT} detour",
            )
            return plan

        plan = TurnPlan(agent=_front_door_agent(), mode=_DRAFT, task=active_task_obj,
                        reason=f"{_DRAFT} task owns refinement")
        _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                            live_route_layer, f"{_DRAFT} task active")
        return plan
    # The draft acts (draft_work / show_example) are the prose-intake signal.
    _prose_workflow_intake = _draft_act
    # A fast path may serve the draft; it may not substitute for perception when another
    # sole-continue kind is sticky. Cognition
    # already labeled continue / detour / new_task; perception owns the transition.
    _yield_prose_to_d4 = False
    if (
        _prose_workflow_intake
        and isinstance(current_active, dict)
        and _active_kind not in ("", None)
        and not _is_draft(_active_kind)
        and not _is_succ(_active_kind)
    ):
        try:
            from conversation_control_plane.task_pin_contract import (
                SOLE_CONTINUE_KINDS as _SCK_YIELD,
            )

            _yield_prose_to_d4 = str(_active_kind or "") in _SCK_YIELD
        except Exception:  # noqa: BLE001
            _yield_prose_to_d4 = bool(_active_kind)
        if _yield_prose_to_d4:
            logger.info(
                "prose intake yields to D4 sticky_kind=%s conv=%s",
                _active_kind, conversation_id,
            )
    if (
        _prose_workflow_intake
        and bool(_DRAFT)
        and not _is_draft(_active_kind)
        and not _is_succ(_active_kind)
        and not _yield_prose_to_d4
    ):
        try:
            if ORDERED_STEPS in _material(query):
                # Do not hand a plan the host still holds open to the committer:
                # the plan's open is cognition's alone; code only refuses the steal.
                _pack_ok_builder = True
                try:
                    # One act per turn: the host decides whether explicit steps may
                    # open the successor here (its own plans may hold them).
                    _pack_ok_builder, _pack_block = _HOST.authority.may_open(
                        _SUCC, context=context if isinstance(context, dict) else None, query=query,
                    )
                except Exception:  # noqa: BLE001
                    _pack_ok_builder, _pack_block = True, "probe_failed"
                if _pack_ok_builder:
                    plan = TurnPlan(
                        agent=_COMMITTER,
                        mode="active_task",
                        task=ActiveTask(
                            agent=_COMMITTER,
                            phase="active",
                            awaiting="in_progress",
                            kind=_SUCC,
                        ),
                        reason=(
                            "Explicit ordered step list — workflow_builder owns IR "
                            "(not bot0 drafting)"
                        ),
                    )
                    begin_task(
                        db, tenant_id, conversation_id, agent=_COMMITTER,
                        phase="active", awaiting="in_progress",
                        kind=_SUCC,
                        pending_ref=f"{_COMMITTER}:{conversation_id}",
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan, live_route_intent,
                        live_route_layer, f"explicit steps bypass {_DRAFT}",
                    )
                    return plan
                logger.info(
                    "explicit-steps builder open blocked for pack spine "
                    "reason=%s conv=%s",
                    _pack_block,
                    conversation_id,
                )
        except Exception:  # noqa: BLE001 — structural guard must never break routing
            logger.debug("explicit-steps %s bypass skipped", _DRAFT, exc_info=True)

        # Pin re-entry: an identity pin forbids a greenfield draft unless
        # cognition marks new_process (pin_reentry_open_contract).
        from conversation_control_plane.pin_reentry_open_contract import (
            drafting_open_blocked_reason as _draft_block_reason,
            may_begin_greenfield_drafting as _may_open_draft,
        )

        if not _may_open_draft(context=context, query=query):
            _why = _draft_block_reason(context=context, query=query)
            logger.info(
                "decide_turn refused greenfield %s open: %s", _DRAFT,
                _why or "pin_reentry",
            )
            # Fall through — pin-bound leaves / the front door with the pin in view
        else:
            # Open the draft task so the NEXT turn (the answer to its first question)
            # is owned by the draft. Cognition's open signal only — never a phrase match.
            if current_active:
                suspend_active(db, tenant_id, conversation_id, reason=f"{_DRAFT}_detour")
            _open_q = (query or "").strip()
            _open_seed_kind = "none"
            _open_domain = _open_q[:500] if len(_open_q) > 10 else None
            try:
                # A draft act carries no task_text (only handoff does): the topic
                # candidate is the message itself.
                _open_seed_kind, _named_topic = _HOST.work.open_topic(
                    _open_q,
                    seed_kind=(
                        _router_evidence.get("seed_kind", "none")
                        if _role == "draft"
                        else "none"
                    ),
                )
                if _open_seed_kind != "none":
                    _open_domain = _named_topic or None
            except Exception:  # noqa: BLE001
                _open_seed_kind = "none"
            _open_payload: dict[str, Any] = {"draft": None}
            if draft_payload_key("topic"):
                _open_payload[draft_payload_key("topic")] = _open_domain
            _open_payload["intake_seed"] = _open_q
            _seed_key = draft_payload_key("seed_kind")
            if _open_seed_kind != "none" and _seed_key:
                _open_payload[_seed_key] = _open_seed_kind
                _open_payload["intake"] = {_seed_key: _open_seed_kind}

            task = begin_task(
                db, tenant_id, conversation_id, agent=_front_door_agent(), kind=_DRAFT,
                phase="awaiting_details",
                pending_ref=pending_ref_for(_DRAFT, conversation_id),
                payload=_open_payload,
            )
            if isinstance(task, dict):
                task_obj = ActiveTask(**{k: v for k, v in task.items()
                                         if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")})
            else:
                task_obj = ActiveTask(
                    agent=_front_door_agent(),
                    phase="awaiting_details",
                    kind=_DRAFT,
                    payload=_open_payload,
                )
            plan = TurnPlan(agent=_front_door_agent(), mode=_DRAFT, task=task_obj,
                            reason=f"open {_DRAFT} task (draft act)")
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, f"{_DRAFT} task opened")
            return plan

    # --- Step 3.9 (IC4) retired, the router-ambiguity clarifier keyed
    # on ``live_route_intent == "ambiguous"``, which no producer sends now —
    # chat passes the decided act's agent. Ambiguity is the boundary's
    # ``choose_path`` act, decided once.

    # --- Step 4: active_task awaiting (simple shape match using live as proxy for "does message answer it") ---
    # If there is an active_task with an "awaiting" (e.g. awaiting name, awaiting confirmation),
    # and the user message plausibly answers it, we route to that agent and update the phase.
    # This is deterministic (no classifier). The live route is used only as a proxy
    # for the "does the message look like an answer" heuristic.
    if current_active:
        awaiting = current_active.get("awaiting")
        agent = _canonical(current_active.get("agent", ""))
        merged_ctx = {**(context or {}), **control}
        if _is_committer(agent):
            try:
                if _HOST.work.release_if_done(
                    db, tenant_id, conversation_id, merged_ctx, current_active,
                ):
                    current_active = None
            except Exception:  # noqa: BLE001 — release must never block routing
                logger.debug("post-commit release of the committer's task in decide_turn failed", exc_info=True)

    # A host-declared act on the pinned work (an armed ask) runs after the confirmed
    # switch and the post-commit release, before sticky continue: cognition's act
    # beats a leftover committer.
    try:
        _s3_wf = _HOST.references.routed_subject(
            context if isinstance(context, dict) else {},
            intent=live_route_intent,
            layer=live_route_layer,
        )
    except Exception:  # noqa: BLE001
        _s3_wf = ""
        logger.debug("routed-subject probe skipped", exc_info=True)
    if _s3_wf:
        return TurnPlan(
            agent=_front_door_agent(),
            mode="continue",
            reason=f"the route opens a surface on pinned {_s3_wf} (front door, not a handoff)",
        )

    if current_active:
        # A task with a phase and no awaiting cannot be continued into — the
        # branch below reads `awaiting` and, finding none, hands the turn to
        # prose. Recover it from the last card the user was actually shown
        # before that read happens (one message behind the hollow turn that
        # buried it). Only reaches rows
        # stranded before `arm_fat_leaf_awaiting` existed; a healthy task
        # fails the guard and nothing is written.
        try:
            from conversation_control_plane.claimed_turn_complete_contract import (
                heal_stranded_awaiting as _heal_awaiting,
            )

            _healed = _heal_awaiting(
                db,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                active_task=current_active,
            )
            if _healed:
                current_active = {**current_active, "awaiting": _healed}
                logger.info(
                    "STRANDED_AWAITING_HEALED conv=%s awaiting=%s — recovered "
                    "from the last card shown; the turn can continue.",
                    conversation_id, _healed,
                )
        except Exception:  # noqa: BLE001 — a repair never blocks routing
            logger.debug("stranded awaiting heal skipped", exc_info=True)

        awaiting = current_active.get("awaiting")
        agent = _canonical(current_active.get("agent", ""))
        active_task_obj = ActiveTask(**{k: v for k, v in current_active.items()
                                        if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")})

        # Perception — what this turn wants RELATIVE to the active task. The LLM
        # owns perception; decide_turn owns the transition + the ledger write. The
        # classifier's fast-paths short-circuit the obvious cases (exact commands,
        # a fresh titled spec) without an LLM call. If the
        # classifier errors, intent stays None and we fall back to the heuristic
        # below — perception must never explode routing.
        intent = None
        intent_source = "heuristic"
        perceived = None
        try:
            perceived = _perceive_relative_intent(
                db, tenant_id, query=query,
                active_task=current_active, suspended_tasks=suspended,
                messages=messages,
            )
            intent, intent_source = perceived.intent, perceived.source
        except Exception:  # noqa: BLE001 — perception must never explode routing
            logger.debug("decide_turn classifier failed → heuristic", exc_info=True)

        # Stream change under sticky sole-continue: cognition named new_task /
        # handoff (or a different-stream act). Code owns Switch/Stay — do not
        # silent begin_task. A bounded detour keeps the owner.
        try:
            from conversation_control_plane.ledger_conflict_adjudication_contract import (
                Verdict as _KindVerdict,
                adjudicate_sticky_kind_change as _adj_kind,
                departure_target_agent as _dep_agent,
            )

            # Both read the turn's decision themselves; no signal (or
            # a SimpleNamespace stand-in for one) is threaded through.
            _kadj = _adj_kind(current_active)
            _cur_agent = _canonical(current_active.get("agent") or _front_door_agent())
            _to = _dep_agent(current_active)
            # An ASK without a named destination is not a switch to the committer.
            # Defaulting an empty `_dep_agent` to it turned a concept detour into
            # "you're still deciding whether to switch". A switch to the agent
            # already in control is the self-switch cousin of the same default.
            if (
                _kadj.verdict is _KindVerdict.ASK
                and _to
                and _canonical(_to) != _cur_agent
            ):
                propose_switch(
                    db, tenant_id, conversation_id,
                    from_agent=_cur_agent,
                    to_agent=_canonical(_to),
                    original_message=query or "",
                )
                plan = TurnPlan(
                    agent=_cur_agent,
                    mode="switch_confirm",
                    task=active_task_obj,
                    reason=_kadj.reason,
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "sticky kind Switch/Stay",
                )
                return plan
            # A concept question plus a named draft act is not Switch/Stay
            # and not a perception switch to the front door. Complete the concept thread and open the
            # named owner once. Destination comes from departure_target_agent
            # (already computed as _to) — do not invent a default agent.
            if (
                _kadj.verdict is _KindVerdict.COGNITION_WINS
                and _draft_act
                and getattr(
                    KIND_REGISTRY.get(str(current_active.get("kind") or "")),
                    "left_by_draft_act", False,
                )
                and _to
                and _canonical(_to) != _cur_agent
            ):
                _left_kind = str(current_active.get("kind") or "")
                try:
                    complete_task(
                        db, tenant_id, conversation_id, agent=_front_door_agent(),
                        reason="superseded",
                        task_id=(
                            current_active.get("task_id")
                            if isinstance(current_active.get("task_id"), str)
                            else None
                        ),
                    )
                    _dest = _canonical(_to)
                    _dest_kind = ledger_kind_for_agent(_dest)
                    begin_task(
                        db, tenant_id, conversation_id, agent=_dest,
                        phase="active", awaiting="in_progress",
                        kind=_dest_kind,
                        pending_ref=f"{_dest}:{conversation_id}",
                    )
                    plan = TurnPlan(
                        agent=_dest,
                        mode="active_task",
                        task=ActiveTask(
                            agent=_dest,
                            phase="active",
                            awaiting="in_progress",
                            kind=_dest_kind,
                        ),
                        reason=(
                            f"leave {_left_kind} for named draft "
                            f"({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan,
                        live_route_intent, live_route_layer,
                        f"{_left_kind} leave named draft",
                    )
                    return plan
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "named-draft leave skipped",
                        exc_info=True,
                    )
        except Exception:  # noqa: BLE001
            logger.debug("sticky kind change adjudication skipped", exc_info=True)

        specialized_agents = _specialist_agents()
        # ── Precedence. The misroute came from letting a
        # non-deterministic classifier/route flip a transition. The key distinction is GATE vs MID-FLIGHT:
        #   • AT A SPECIFIC GATE (awaiting a confirmation / a name / …): the user's affirmative/answer
        #     CONTINUES the task; a flaky divergent route or a flaky "handoff" must NOT override it.
        #     ("lets go ahead" on awaiting-confirmation = the misroute.)
        #   • MID-FLIGHT (awaiting == "in_progress", no specific gate): a divergent specialist route, or a
        #     handoff, is a likely NEW task / real switch (e.g. saving a fresh spec).
        # Precedence: new_task(explicit) > mid-flight-route-claim > abandon > handoff(named|mid-flight) >
        #             CONTINUE active (wins at a gate) > detour.
        at_specific_gate = bool(awaiting) and awaiting != "in_progress"
        divergent_specialist = (
            live_route_intent in specialized_agents and live_route_intent != agent
        )
        # A divergent route claims a NEW task only MID-FLIGHT — never at a gate (this is the misroute fix).
        # Confidence-gated: a perceived CONTINUE always resumes (
        # "continue resumes, never switches" — dropped from this set), and an unclear/None
        # turn only lets a divergent specialist route CLAIM a new task when the classifier is
        # CONFIDENT (>= 0.7, raised from 0.5: at 0.5 a flaky
        # borderline classification could still hijack an ambiguous turn and auto-suspend
        # the active task with no confirmation; THE canonical misroute family). A
        # low-confidence "Let's go" must NOT silently switch agents — it falls through to
        # the resume branch below (assume-resume). A true low-confidence "go where?"
        # clarify gate is the follow-up (needs a TurnPlan clarify surface).
        _route_conf = float(getattr(perceived, "confidence", 0.0) or 0.0)
        route_claims_new_task = (
            divergent_specialist
            and not at_specific_gate
            and intent in ("continue", "unclear", None)
            and _route_conf >= 0.7
        )

        # A clear new topic while the same heavy agent is active starts new work; it does
        # not continue the old draft. When the router routed it to that agent and it is
        # substantial (not a short answer to what is awaited), treat it as new_task.
        # This prevents a turn hung on mismatched earlier state.
        fresh_new_spec = (
            live_route_intent in (KIND_REGISTRY[_SUCC].route_intents if _SUCC in KIND_REGISTRY else ())
            and _is_committer(agent)
            and not at_specific_gate
            and len(q) > 10   # substantial new description, not short confirmation
            # A perceived CONTINUE resumes (above) — a length check
            # may not turn cognition's "continue" into a new task.
            and intent in (None, "unclear", "handoff")
        )

        # 1) Explicit new task, OR (mid-flight only) a divergent route claiming one → suspend (resumable)
        # + begin the new one — gated so it cannot fire at a confirmation gate.
        # A message cannot displace the task it opened. The worker
        # re-decides the message the main process already admitted; reading
        # its own task as "previous work" suspended and re-began the committer
        # inside one turn.
        from conversation_control_plane.admission_contract import (
            opened_by_this_message as _opened_by_this_message,
        )

        if _opened_by_this_message(current_active) and (
            intent == "new_task" or route_claims_new_task or fresh_new_spec
        ):
            plan = TurnPlan(
                agent=agent, mode="active_task", task=active_task_obj,
                reason=f"task opened by this message continues ({intent_source})",
            )
            _maybe_log_conflict(
                db, tenant_id, conversation_id, plan, live_route_intent,
                live_route_layer, "same message: own task is not displaced",
            )
            return plan
        if intent == "new_task" or route_claims_new_task or fresh_new_spec:
            # A named draft act on an already-open draft or successor task is
            # that task's work, not a perception suspend.
            try:
                from conversation_control_plane.pre_decide_owner_contract import (
                    named_acts_continue_task_kind as _named_own_d4,
                )

                if _named_own_d4(str(current_active.get("kind") or "")):
                    plan = TurnPlan(
                        agent=agent, mode="active_task", task=active_task_obj,
                        reason=(
                            "D4 named act is the open owner's work "
                            f"({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan,
                        live_route_intent, live_route_layer,
                        "D4 named-act keep owner",
                    )
                    return plan
            except Exception:  # noqa: BLE001
                logger.debug("D4 named-act keep skipped", exc_info=True)
            try:
                if CONTROL in _finite_act(q) and str(
                    current_active.get("kind") or ""
                ) in tuple(k for k in (_SUCC, _DRAFT) if k):
                    plan = TurnPlan(
                        agent=agent, mode="active_task", task=active_task_obj,
                        reason=(
                            "D4 control act is the open owner's work "
                            f"({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan,
                        live_route_intent, live_route_layer,
                        "D4 control act keeps the open owner",
                    )
                    return plan
            except Exception:  # noqa: BLE001
                logger.debug("D4 control-act keep skipped", exc_info=True)
            # An armed ask owns this turn: a new task must not suspend it. An ask that takes
            # over continues its own task; one that keeps the open task continues it under the
            # ask's agent.
            try:
                _nt_ask = _armed(_asks.NEW_TASK)
                if _nt_ask is not None:
                    _cur = current_active if isinstance(current_active, dict) else None
                    if _nt_ask.takes_over:
                        _nt_agent = _nt_ask.agent
                        _nt_task = ActiveTask(
                            agent=_nt_ask.agent,
                            phase=str((_cur or {}).get("phase") or _nt_ask.phase),
                            awaiting=_nt_ask.awaiting,
                            kind=_nt_ask.kind,
                            pending_ref=(
                                (_cur or {}).get("pending_ref")
                                or pending_ref_for(_nt_ask.kind, conversation_id)
                            ),
                        )
                    else:
                        _nt_agent = _canonical(
                            (_cur or {}).get("agent") or _nt_ask.agent,
                        )
                        _nt_task = ActiveTask(
                            agent=_nt_agent,
                            phase=str(_cur.get("phase") or "active"),
                            awaiting=awaiting or "in_progress",
                            kind=str(_cur.get("kind") or "") or None,
                            payload=(
                                _cur.get("payload")
                                if isinstance(_cur.get("payload"), dict)
                                else None
                            ),
                            pending_ref=_cur.get("pending_ref"),
                        ) if _cur is not None else None
                    plan = TurnPlan(
                        agent=_nt_agent,
                        mode="continue",
                        task=_nt_task,
                        reason=(
                            f"{_nt_ask.label} — suppress new_task "
                            f"steal ({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan, live_route_intent,
                        live_route_layer, f"D4 new_task suppressed ({_nt_ask.label})",
                    )
                    return plan
            except Exception:  # noqa: BLE001
                logger.debug("armed ask new_task suppress skipped", exc_info=True)
            new_agent = live_route_intent or agent
            suspend_active(db, tenant_id, conversation_id, reason="new_task_while_active")
            _new_kind = ledger_kind_for_agent(new_agent)
            begin_task(db, tenant_id, conversation_id, agent=new_agent,
                       phase="active", awaiting="in_progress",
                       kind=_new_kind,
                       pending_ref=f"{new_agent}:{conversation_id}")
            reason_source = (
                f"live_route_override:{live_route_layer}" if route_claims_new_task else intent_source
            )
            plan = TurnPlan(agent=new_agent, mode="active_task",
                            task=ActiveTask(
                                agent=new_agent, phase="active", awaiting="in_progress",
                                kind=_new_kind,
                            ),
                            reason=f"D4 new_task while active ({reason_source})")
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, "D4 new_task suspends active")
            return plan

        # 2) Explicit abandon — destructive sole-continue wipe.
        # Low-confidence abandon (abuse/vent/mislabeled control) must NOT complete
        # the active task (an insult read as abandon at 0.7 destroyed the open
        # work and left a garbled draft). Same confidence floor as
        # mid-flight route claims (0.7 is not enough for permanent complete).
        if intent == "abandon":
            # An armed ask owns free text: a soft abandon label must not wipe it mid-flight.
            # Exact reset still wins earlier (is_exact_reset_command).
            try:
                _ab_ask = _armed(_asks.ABANDON)
                if _ab_ask is not None:
                    if _ab_ask.takes_over:
                        _ab_agent = _ab_ask.agent
                        _ab_task = ActiveTask(
                            agent=_ab_ask.agent,
                            phase=str(current_active.get("phase") or _ab_ask.phase),
                            awaiting=_ab_ask.awaiting,
                            kind=_ab_ask.kind,
                            pending_ref=(
                                current_active.get("pending_ref")
                                or pending_ref_for(_ab_ask.kind, conversation_id)
                            ),
                        ) if isinstance(current_active, dict) else None
                    else:
                        _ab_agent = agent
                        _ab_task = ActiveTask(
                            agent=str(current_active.get("agent") or agent),
                            phase=str(current_active.get("phase") or "active"),
                            awaiting=awaiting or "in_progress",
                            kind=str(current_active.get("kind") or "") or None,
                            payload=(
                                current_active.get("payload")
                                if isinstance(current_active.get("payload"), dict)
                                else None
                            ),
                            pending_ref=current_active.get("pending_ref"),
                        ) if isinstance(current_active, dict) else None
                    plan = TurnPlan(
                        agent=_ab_agent,
                        mode="continue",
                        task=_ab_task,
                        reason=(
                            f"D4 abandon suppressed — {_ab_ask.label} "
                            f"({intent_source})"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan, live_route_intent,
                        live_route_layer, f"D4 abandon suppressed ({_ab_ask.label})",
                    )
                    return plan
            except Exception:  # noqa: BLE001
                logger.debug("armed ask abandon suppress skipped", exc_info=True)
            if _route_conf < 0.85:
                # Fail soft: resume active; never open a new stream from the insult.
                plan = TurnPlan(
                    agent=agent,
                    mode="continue",
                    task=ActiveTask(
                        agent=str(current_active.get("agent") or agent),
                        phase=str(current_active.get("phase") or "active"),
                        awaiting=awaiting or "in_progress",
                        kind=str(current_active.get("kind") or "") or None,
                        payload=(
                            current_active.get("payload")
                            if isinstance(current_active.get("payload"), dict)
                            else None
                        ),
                        pending_ref=current_active.get("pending_ref"),
                    ) if isinstance(current_active, dict) else None,
                    reason=(
                        f"D4 abandon low_conf={_route_conf:.2f} "
                        f"— resume active ({intent_source})"
                    ),
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "D4 abandon low_conf fail-soft",
                )
                return plan
            # Model A: abandon is a distinct journal event (not complete).
            complete_task(
                db,
                tenant_id,
                conversation_id,
                agent=agent,
                reason="abandon",
                task_id=(
                    current_active.get("task_id")
                    if isinstance(current_active.get("task_id"), str)
                    else None
                ),
            )
            # High-conf abandon is a full wipe of sole-continue streams —
            # stamp abandon so the host clears the task's pins and seed and
            # never "destroy then reopen" a gibberish draft.
            plan = TurnPlan(
                agent=_front_door_agent(),
                mode="command",
                reason=f"D4 abandon active ({intent_source})",
            )
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, "D4 abandon")
            return plan

        # 3) Handoff → silent ledger transfer when a target is NAMED, or when MID-FLIGHT with
        # sufficient confidence. Agents are background infrastructure — do not interrogate the
        # user with Switch/Stay unless the destination is ambiguous (no target). At a gate with
        # no named target, a flaky "handoff" falls through to continue/resume.
        # A TARGETLESS mid-flight handoff uses the live router's guess only when confident
        # (>= 0.7); below that, resume instead of guessing.
        _named_target = bool(perceived and getattr(perceived, "target_task", None))
        if intent == "handoff" and (
            _named_target or (not at_specific_gate and _route_conf >= 0.7)
        ):
            to_agent = _canonical((perceived.target_task if perceived else "") or "") or live_route_intent or agent
            from conversation_control_plane.handoff_guard import (
                append_handoff_trace,
                read_handoff_trace,
                would_ping_pong,
            )
            _trace = read_handoff_trace(context)
            if would_ping_pong(_trace, from_agent=agent, to_agent=to_agent):
                _emit(
                    db,
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    event="handoff_ping_pong_blocked",
                    details={"from_agent": agent, "to_agent": to_agent},
                )
                plan = TurnPlan(
                    agent=_front_door_agent(),
                    mode="detour",
                    task=active_task_obj,
                    reason="hot_potato_guard: handoff ping-pong blocked",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "hot_potato_guard",
                )
                return plan
            suspend_active(db, tenant_id, conversation_id, reason="handoff_while_active")
            _to_kind = ledger_kind_for_agent(to_agent)
            begin_task(
                db, tenant_id, conversation_id, agent=to_agent,
                phase="active", awaiting="in_progress",
                kind=_to_kind,
                pending_ref=f"{to_agent}:{conversation_id}",
            )
            append_handoff_trace(
                db,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                from_agent=agent,
                to_agent=to_agent,
                prior_trace=_trace,
            )
            plan = TurnPlan(
                agent=to_agent,
                mode="active_task",
                task=ActiveTask(
                    agent=to_agent, phase="active", awaiting="in_progress",
                    kind=_to_kind,
                ),
                reason=f"D4 handoff silent ({intent_source})",
            )
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, "D4 handoff silent")
            return plan

        # 4) CONTINUE / resume the active task — the default; WINS at a gate (the misroute fix): a
        # continue / ambiguous-but-answering / targetless-handoff message resumes; it never switches.
        # A router break to the front door is the one detour exception (an explicit
        # "this is a question for the front door" signal).
        # A decided ``continue`` IS the decision to stay on the open task;
        # the route label for a continue of a front-door-owned task
        # is just that task's owner, not a break to the front door.
        route_broke_to_bot0 = live_route_intent == _front_door_agent() and _act != "continue"
        heuristic_answers = bool(awaiting) and (len(q) > 3 or "name" in awaiting.lower())
        # A perceived CONTINUE can resume even when the router broke to the front door, but
        # only at a specific gate where the user is plausibly answering the active task.
        # Mid-flight, with no gate, front-door routes are detours: an inventory read must not
        # be swallowed by a stale active task just because the relative-task classifier said
        # "continue".
        bot0_midflight_detour = route_broke_to_bot0 and not at_specific_gate
        # Finite confirm/decline at an *armed* gate (or sole-continue stream) is
        # continue-shaped for resume + session reorient — independent of router
        # label. Bare "yes" after 10h at cost_profile_save_confirm was missing
        # reorient when the router did not emit intent=continue.
        _finite_gate_ack = False
        if at_specific_gate or bool(awaiting):
            try:
                from conversation_control_plane.finite_confirm_grammar import (
                    is_exact_confirm_or_decline as _is_finite_ack,
                )

                _finite_gate_ack = _is_finite_ack(query)
            except Exception:  # noqa: BLE001
                _finite_gate_ack = False
            if not _finite_gate_ack:
                _finite_gate_ack = SAVE in _finite_act(query or "", open_task=current_active)
        continues = (
            (intent == "continue" and not bot0_midflight_detour)
            or (intent in (None, "unclear", "handoff") and heuristic_answers and not route_broke_to_bot0)
            or (_finite_gate_ack and at_specific_gate and not bot0_midflight_detour)
        ) and not fresh_new_spec  # fresh new spec wins over heuristic continue for same agent
        # An open task is not evidence this turn continues it: the host may demote the
        # continue (authority.may_continue). A finite yes / no still continues.
        if continues:
            try:
                if not _HOST.authority.may_continue(
                    active_agent=agent,
                    live_route_intent=live_route_intent,
                    awaiting=awaiting,
                    query=query,
                    finite_gate_ack=_finite_gate_ack,
                    classifier_continue=(intent == "continue"),
                ):
                    continues = False
            except Exception:  # noqa: BLE001
                logger.debug("decide_turn: best-effort step skipped", exc_info=True)
        # An armed ask whose agent holds the open task (or the front door) keeps it
        # continuing: never a detour into front-door ceremony.
        if not continues:
            _cont_ask = _armed(_asks.CONTINUE)
            if _cont_ask is not None and agent in (_cont_ask.agent, _front_door_agent()):
                continues = True
                if agent in (_front_door_agent(), ""):
                    agent = _cont_ask.agent
        # Session reorient: specific gates OR sole-continue mid-stream after long gap.
        # (Silent "continue" after hours is a multi-turn trust failure — all paints.)
        _kind_for_stale = str(current_active.get("kind") or "").strip()
        try:
            from conversation_control_plane.multi_turn_stream_contract import (
                is_sole_continue_kind as _is_sole_cont,
            )
            _sole_for_stale = _is_sole_cont(_kind_for_stale) or _is_succ(_kind_for_stale)
        except Exception:  # noqa: BLE001
            _sole_for_stale = _is_succ(_kind_for_stale)
        # Reorient also when finite ack + multi-turn even if continues stayed
        # false (router mislabel) — still before silent commit of a 10h-old gate.
        _reorient_candidate = continues or (
            _finite_gate_ack and (_sole_for_stale or at_specific_gate)
        )
        if _reorient_candidate and (at_specific_gate or _sole_for_stale):
            from conversation_control_plane.session_staleness import (
                should_reorient_before_acting as _should_reorient,
            )
            if _should_reorient(db, context=context, query=query):
                plan = TurnPlan(
                    agent=_front_door_agent(),
                    mode="detour",
                    task=active_task_obj,
                    reason="session_staleness reorient",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "session_staleness reorient",
                )
                return plan
            if (context or {}).get("session_reorientation_pending"):
                plan = TurnPlan(
                    agent=_front_door_agent(),
                    mode="detour",
                    task=active_task_obj,
                    reason="session_staleness awaiting ack",
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "session_staleness awaiting ack",
                )
                return plan
        if continues:
            try:
                from conversation_control_plane.claimed_turn_complete_contract import (
                    confirm_fails_soft_to_redisplay as _failsoft_pick,
                )

                if _failsoft_pick(awaiting=awaiting, query=query):
                    # "ok" at a picker is not a pick.
                    # Clearing awaiting here sent the turn to the agent's model
                    # with nothing to continue — a hollow recap.
                    plan = TurnPlan(
                        agent=agent,
                        mode="active_task",
                        task=active_task_obj,
                        reason=(
                            f"failsoft_redisplay fat_leaf awaiting={awaiting}"
                        ),
                    )
                    _maybe_log_conflict(
                        db, tenant_id, conversation_id, plan,
                        live_route_intent, live_route_layer,
                        "failsoft_redisplay fat_leaf",
                    )
                    return plan
            except Exception:  # noqa: BLE001 — fail-soft must never block continue
                logger.debug("failsoft fat-leaf redisplay skipped", exc_info=True)
            plan = TurnPlan(agent=agent, mode="active_task", task=active_task_obj,
                            reason=f"active_task continue for {awaiting} ({intent_source})")
            _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                                live_route_layer, "active_task continue")
            update_phase(db, tenant_id, conversation_id, agent=agent,
                         phase=current_active.get("phase", "active"), awaiting=None)
            return plan

        # 4b) Cognition named an act the OPEN TASK owns — that is the task's own
        # work arriving, not a side question. A pasted process that names a draft
        # act while the successor is open would otherwise fall through to (5) and
        # reach a general orchestrator, though the owner was declared the whole
        # time. Fails closed on an unnamed turn.
        try:
            from conversation_control_plane.pre_decide_owner_contract import (
                named_acts_continue_task_kind,
            )

            if named_acts_continue_task_kind(
                str(current_active.get("kind") or ""),
            ):
                plan = TurnPlan(
                    agent=agent, mode="active_task", task=active_task_obj,
                    reason=(
                        f"active_task continue: cognition named the task's own "
                        f"act ({intent_source})"
                    ),
                )
                _maybe_log_conflict(
                    db, tenant_id, conversation_id, plan, live_route_intent,
                    live_route_layer, "active_task continue (named act)",
                )
                update_phase(db, tenant_id, conversation_id, agent=agent,
                             phase=current_active.get("phase", "active"),
                             awaiting=None)
                return plan
            # Cognition missed the flag: the open owner still owns a
            # process-body turn. Never detour it into a general orchestrator.
            # A named foreign act is not a missed flag — never
            # reinterpret it as process body.
            _open_kind = str(current_active.get("kind") or "")
            if _is_draft(_open_kind) or _is_succ(_open_kind):
                try:
                    from conversation_control_plane.pre_decide_owner_contract import (
                        named_acts_are_foreign_to_task_kind as _named_foreign_d4,
                    )

                    if _named_foreign_d4(_open_kind):
                        pass
                    elif SEED in _material(query or ""):
                        if (
                            _is_succ(_open_kind)
                            or _is_committer(agent)
                        ):
                            plan = TurnPlan(
                                agent=agent, mode="active_task",
                                task=active_task_obj,
                                reason=(
                                    "active_task continue: process body on "
                                    f"open owner ({intent_source})"
                                ),
                            )
                            _maybe_log_conflict(
                                db, tenant_id, conversation_id, plan,
                                live_route_intent, live_route_layer,
                                "active_task continue (process body)",
                            )
                            update_phase(
                                db, tenant_id, conversation_id, agent=agent,
                                phase=current_active.get("phase", "active"),
                                awaiting=None,
                            )
                            return plan
                        complete_task(
                            db, tenant_id, conversation_id, agent=_front_door_agent(),
                            reason="superseded",
                            task_id=(
                                current_active.get("task_id")
                                if isinstance(current_active.get("task_id"), str)
                                else None
                            ),
                        )
                        from conversation_control_plane.ledger import (
                            handoff as _d4_proc_handoff,
                        )

                        _d4_proc_handoff(
                            db, tenant_id, conversation_id,
                            target_agent=_COMMITTER,
                            task_text="in_progress",
                            reason=f"process body on {_DRAFT}",
                        )
                        plan = TurnPlan(
                            agent=_COMMITTER,
                            mode="active_task",
                            task=ActiveTask(
                                agent=_COMMITTER,
                                phase="active",
                                awaiting="in_progress",
                                kind=_SUCC,
                            ),
                            reason=(
                                f"process body on {_DRAFT} — {_COMMITTER} owns "
                                f"extract ({intent_source})"
                            ),
                        )
                        _maybe_log_conflict(
                            db, tenant_id, conversation_id, plan,
                            live_route_intent, live_route_layer,
                            f"D4 process body {_DRAFT} handoff",
                        )
                        return plan
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "process-body owner continue skipped", exc_info=True,
                    )
        except Exception:  # noqa: BLE001 — a rescue must never break the turn
            logger.debug("named-act continue check skipped", exc_info=True)

        # 5) Otherwise a detour while active (a side question; answer then offer resume).
        plan = TurnPlan(agent=live_route_intent, mode="detour", task=active_task_obj,
                        reason=f"detour while active_task present ({intent_source})")
        _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent,
                            live_route_layer, "detour while active_task")
        return plan

    # --- Step 5/6/7: detour classification + resume from suspended + default ---
    # Use the router's proposed agent (live_route_intent) as the outcome.
    # The real implementation will call the (demoted) classifier only for genuine detours.
    # Check for resume from suspended first (step 6): if a suspended task's "awaiting"
    # plausibly matches the message, we resume it (after resolve_pending in real code).
    # When the live router broke to the front door, this turn is a detour — do
    # NOT auto-resume a suspended heavy task. Resume only when the bounded LLM
    # classifier perceives continue/resume targeting the suspended agent.
    route_broke_to_bot0 = live_route_intent == _front_door_agent() and _act not in ("continue", "resume")
    for s in suspended:
        s_agent = _canonical(s.get("agent", ""))
        if not s.get("awaiting") or route_broke_to_bot0:
            continue
        perceived = None
        try:
            perceived = _perceive_relative_intent(
                db, tenant_id, query=query,
                active_task=None, suspended_tasks=suspended,
                messages=messages,
            )
        except Exception:  # noqa: BLE001 — perception must never explode routing
            logger.debug("suspended resume classifier failed", exc_info=True)
        intent = getattr(perceived, "intent", None)
        target = _canonical(getattr(perceived, "target_task", "") or "")
        confidence = float(getattr(perceived, "confidence", 0.0) or 0.0)
        if not (
            intent in ("continue", "resume")
            and confidence >= 0.5
            and (not target or target == s_agent)
        ):
            continue
        # resolve_pending per contract before resume (degrades on missing/stale)
        ref = s.get("pending_ref")
        resolved = _resolve_pending_for_agent(db, tenant_id, conversation_id, s_agent, ref)
        if resolved and resolved.get("status") in ("missing", "stale"):
            _emit(db, tenant_id=tenant_id, conversation_id=conversation_id,
                  event="task_resume_failed_no_pending_ref",
                  details={"agent": s_agent, "pending_ref": ref, "status": resolved.get("status")})
            # prune this suspended entry
            kept = [t for t in suspended if t.get("pending_ref") != ref]
            # (in real, use ledger to update the list under lock)
            continue

        plan = TurnPlan(agent=s_agent, mode="resume",
                        task=ActiveTask(**{k: v for k, v in s.items()
                                           if k in ("agent", "phase", "awaiting", "pending_ref", "kind", "payload")}),
                        reason=f"Resume suspended task: {s_agent}")
        _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent, live_route_layer,
                            "would resume suspended task")
        # Record the resume in the ledger
        resume_task(db, tenant_id, conversation_id, agent=s_agent)
        return plan

    # Default to live classification result, seed ledger for heavy agents
    # This is step 7 (the front door) or a fresh heavy start.
    mode = "fresh" if (live_route_intent or _front_door_agent()) == _front_door_agent() else "active_task"
    target = live_route_intent or _front_door_agent()
    plan = TurnPlan(
        agent=target,
        mode=mode,
        reason=f"Intent router → {target} ({live_route_layer})",
    )

    # The router's agent is a PROPOSAL. Opening its ledger task here
    # left admitted work behind whenever a later leaf answered the turn
    # (a specialist's task opened, never ran, then suspended with
    # no journal row). Admission happens at the agent's dispatch entry —
    # `admission_contract.admit_at_dispatch` — where it is true.
    from conversation_control_plane.admission_contract import propose as _propose

    _propose(
        agent=target,
        router_intent=live_route_intent,
        router_layer=live_route_layer,
        kind=ledger_kind_for_agent(target),
    )

    _maybe_log_conflict(db, tenant_id, conversation_id, plan, live_route_intent, live_route_layer,
                        "default: router proposal (admitted at dispatch)")
    return plan


def _maybe_log_conflict(
    db: Any,
    tenant_id: str,
    conversation_id: str,
    plan: TurnPlan,
    live_intent: str,
    live_layer: str,
    reason: str,
) -> None:
    """Emit ledger_agent_type_conflict only when the shadow plan disagrees with live.

    NOTE: positional params — every call site in decide_turn passes positionally.
    A prior keyword-only (`*`) signature made every call raise TypeError, which
    the host's try/except silently swallowed, so the shadow conflict log never
    populated. Keep this positional so the shadow evidence channel actually works."""
    if plan.agent != live_intent:
        log_platform_event = _HOST.events.log_platform_event
        log_platform_event(
            db,
            "ledger_agent_type_conflict",
            "warning",
            "Shadow decide_turn disagreed with live router",
            tenant_id=tenant_id,
            details={
                "conversation_id": conversation_id,
                "shadow_agent": plan.agent,
                "shadow_mode": plan.mode,
                "live_intent": live_intent,
                "live_layer": live_layer,
                "reason": reason,
                "shadow_reason": plan.reason,
            },
        )
        logger.info(
            "ledger_agent_type_conflict conv=%s shadow=%s live=%s reason=%s",
            conversation_id, plan.agent, live_intent, reason,
        )


def _resolve_pending_for_agent(db: Any, tenant_id: str, conversation_id: str, agent: str, pending_ref: str | None) -> dict | None:
    """Resolve pending per the ConversationalAgent contract.

    The host answers (``agents.resolve_pending_for_agent``): an agent with a pending
    store reads it, and a terminal or cleared state counts as missing/stale.
    An agent without one is optimistically present (the stub contract).
    Called before every resume decision.
    """
    return _HOST.agents.resolve_pending_for_agent(db, tenant_id, conversation_id, agent, pending_ref)
