"""Conversation Control Plane: the kernel that decides who owns each turn.

A conversation with several agents needs one place that decides, every turn,
who owns it: continue the open task, take a detour, resume suspended work, hand
off, or start over. The language model proposes; this kernel decides, records
the decision in a ledger, and keeps it.

A host product plugs in its agents, kinds of work, gates and words through
:mod:`conversation_control_plane.host`, once, at start-up. The kernel imports
nothing of the host.
"""
from __future__ import annotations

__version__ = "0.2.0"
