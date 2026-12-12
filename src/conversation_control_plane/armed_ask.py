"""An armed ask: a question the host put to the person whose answer owns the next turn.

When the host asks for a bounded next act (name this project; keep the parked spec or start a
new one), the same package arms who owns the next free-text turn, so that turn advances the ask
instead of being taken as a new task, a detour or an abandon. The host answers, at a named
moment of the decision, whether such an ask owns this turn; the kernel decides what follows.

Two shapes:

* An ask that **takes over** names its own task (``kind``, ``awaiting``): the kernel continues
  that task, opening it if it is not the open one.
* An ask that **keeps the open task** names only the agent that owns its free text: the kernel
  continues the open task under that agent.
"""
from __future__ import annotations

from dataclasses import dataclass

#: The moments of the decision at which the kernel asks the host.
BEFORE_DRAFT = "before_draft"          # before the draft stream's step
DISCOVERY_DETOUR = "discovery_detour"  # a decided orient / choose-path would open discovery
NEW_TASK = "new_task"                  # a new task would suspend the open one
ABANDON = "abandon"                    # an abandon would complete the open one
CONTINUE = "continue"                  # the open task's owner is deciding whether it continues
PRE_DECIDE = "pre_decide"              # before any decision: who owns the turn's early leaves

MOMENTS: frozenset[str] = frozenset({BEFORE_DRAFT, DISCOVERY_DETOUR, NEW_TASK, ABANDON, CONTINUE, PRE_DECIDE})


@dataclass(frozen=True)
class ArmedAsk:
    """The ask that owns this turn, as the host reports it."""

    #: The agent that owns the answer.
    agent: str
    #: How the ask is named in decision reasons and logs.
    label: str
    #: The task kind the ask continues; empty when it keeps the open task.
    kind: str = ""
    #: The gate the ask awaits (with ``kind``).
    awaiting: str = ""
    #: The phase its task is opened at (with ``kind``).
    phase: str = "active"
    #: The pre-decide owner the ask projects (``PRE_DECIDE``); empty means the agent.
    owner: str = ""

    @property
    def takes_over(self) -> bool:
        return bool(self.kind)
