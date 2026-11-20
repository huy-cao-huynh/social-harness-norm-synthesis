"""Work out who the scheduler is, from who talks to whom."""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from .load import Trace


def find_scheduler(trace: Trace) -> Optional[str]:
    """The agent everyone else talks to, or None.

    - 3+ agents: the one agent connected to every other agent, while every other agent
      talks only to it (a hub). If there is no such hub (e.g. peers all talking to each
      other), there is no scheduler.
    - 2 agents: the receiver of the first message (the one asked to book).
    """
    agents = trace.agents()
    if len(agents) < 2 or not trace.turns:
        return None
    if len(agents) == 2:
        return trace.turns[0]["receiver"]

    partners = defaultdict(set)
    for t in trace.turns:
        partners[t["sender"]].add(t["receiver"])
        partners[t["receiver"]].add(t["sender"])
    for candidate in agents:
        others = [a for a in agents if a != candidate]
        if partners[candidate] == set(others) and all(partners[o] == {candidate} for o in others):
            return candidate
    return None
