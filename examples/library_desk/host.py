"""A reference host: a library help desk, written only against the kernel's public surface.

It is deliberately not Bot0. It has two agents -- ``desk`` (the front door, answers questions)
and ``lender`` (owns a ``loan``: which book, then confirm) -- and registers them, its one kind,
its words and its storage the way any product would, at start-up, in code.

Nothing here reaches into a kernel module's private names. Its acts are its own: ``borrow``
opens a loan, ``ask`` answers a question about the library, and a loan reads the continue
meaning ``renew``. Where the host still has to bend its own words to fit the kernel, the
comment says so: those bends are the findings this host exists to produce.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from typing import Any, Literal

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from conversation_control_plane import agent_spec, host, kind_spec, tables
from conversation_control_plane.agent_spec import AgentSpec
from conversation_control_plane.contract import strip_control_keys
from conversation_control_plane.kind_spec import KindSpec, WhatFollows
from conversation_control_plane.turn_decision_contract import (
    ActSpec,
    ContinueP,
    Proposal,
    extend_kernel_act,
    register_acts,
    register_continue_meanings,
)

TENANT = "library"
FRONT_DOOR = "desk"
LENDER = "lender"
LOAN = "loan"

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")


def database_url() -> str:
    return os.environ.get(
        "REFERENCE_DATABASE_URL",
        "postgresql+psycopg2://reference:reference@localhost:55432/reference",
    )


_factory: Callable[[], Session] | None = None


def session_factory() -> Callable[[], Session]:
    global _factory
    if _factory is None:
        _factory = sessionmaker(bind=create_engine(database_url(), future=True))
    return _factory


def create_schema() -> None:
    with session_factory()() as db:
        db.execute(text(open(SCHEMA, encoding="utf-8").read()))
        db.commit()


def apply_context_updates(db: Session, *, conversation_id: str, tenant_id: str, updates: dict | None) -> None:
    """Merge an agent's context updates, minus any control key: only the ledger writes those."""
    clean = strip_control_keys(updates)
    if not clean:
        return
    db.execute(
        text(
            "UPDATE conversations SET context = COALESCE(context, '{}'::jsonb) || CAST(:u AS jsonb), "
            "updated_at = now() WHERE conversation_id = :cid AND tenant_id = :tid"
        ),
        {"u": json.dumps(clean), "cid": conversation_id, "tid": tenant_id},
    )


EVENTS: list[tuple[str, str]] = []


def log_platform_event(db: Any, event_type: str, severity: str, message: str, *, details=None,
                       tenant_id=None, account_id=None, reference_id=None) -> str | None:
    EVENTS.append((event_type, severity))
    return None


def log_platform_event_bg(event_type: str, severity: str, message: str, *, details=None,
                          tenant_id=None, account_id=None, reference_id=None) -> str | None:
    EVENTS.append((event_type, severity))
    return None


AGENT_WORDS = {FRONT_DOOR: "the help desk", LENDER: "loans"}


class _KindWord:
    def __init__(self, title: str) -> None:
        self.title = title


KIND_WORDS = {LOAN: _KindWord("Borrowing a book")}


def kind_phrase(kind: str, payload: Mapping[str, Any] | None = None) -> str:
    if kind != LOAN:
        return ""
    title = str((payload or {}).get("title") or "").strip()
    return f"borrowing *{title}*" if title else "borrowing a book"


class BorrowP(Proposal):
    """Open a loan, optionally naming the book."""

    act: Literal["borrow"]
    title: str = ""


class AskP(Proposal):
    """A question about the library itself."""

    act: Literal["ask"]
    topic: Literal["opening_hours", "fines", "membership"] = "opening_hours"


class LoanContinueP(ContinueP):
    """``continue`` on a loan may name the book."""

    title: str = ""


ACTS = [
    ActSpec("borrow", BorrowP),
    # A question keeps the open loan: it starts no new work.
    ActSpec("ask", AskP, read_only=True, starts_work=False, role="explain", topic_slot="topic",
            topic_default="opening_hours"),
]

#: Continue meanings the library's steps read, beyond the kernel's.
MEANINGS = ["renew"]

AGENTS = [
    AgentSpec(FRONT_DOOR, front_door=True),
    AgentSpec(LENDER, handler="library_desk.Lender", owns_kind=LOAN, specialist=True,
              route_labels=(LENDER, LOAN)),
]

KINDS = [
    KindSpec(
        kind=LOAN,
        owner_agent=LENDER,
        phases=frozenset({"which_book", "confirming", "lent"}),
        continue_phases=frozenset({"which_book", "confirming"}),
        # The meanings the lender reads. The kernel asks about any other.
        continue_meanings=frozenset({"advance", "confirm", "decline", "question", "renew"}),
        open_phase="which_book",
        opened_by_acts=frozenset({"borrow"}),
        what_follows=WhatFollows(end="The loan is the result; nothing follows."),
    ),
]

#: Every table the library fills. A table is registered whole, once: add a row here, not in a
#: second registration.
TABLES: dict[str, Any] = {
    "decision.act_agents": {"borrow": LENDER},
    # The library lists branches; a pick names one by its branch_id.
    "references.pick_id_fields": {"branch": "branch_id"},
    # A loan's payload carries the book's title; any key not declared is stripped.
    "payload.kind_keys": {LOAN: {"title"}},
}


def register() -> None:
    """Everything the kernel needs from this product, registered once. Idempotent."""
    register_acts(ACTS)
    register_continue_meanings(MEANINGS)
    extend_kernel_act("continue", LoanContinueP)
    agent_spec.register_agents(AGENTS)
    kind_spec.register_kinds(KINDS)
    tables.register_tables(TABLES)
    host.register("storage", session_factory=session_factory, apply_context_updates=apply_context_updates)
    host.register("events", log_platform_event=log_platform_event, log_platform_event_bg=log_platform_event_bg)
    host.register("words", agent_words=AGENT_WORDS, kind_words=KIND_WORDS, kind_phrase=kind_phrase)
    agent_spec.check_agents()
    kind_spec.check_kinds()
    host.check()
