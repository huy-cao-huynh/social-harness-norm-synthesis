"""Load a translated trace (*.acl.json) into flat, ordered acts."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .slots import Slot, parse_slot

SOURCES = {"transcript": "harness", "moltzap-society": "society"}


@dataclass
class Act:
    turn_id: int
    act_id: str
    sender: str
    receiver: str
    performative: str
    action: Optional[str]
    claim: Optional[str]
    meeting: Optional[str]
    slots: List[Slot]
    status: str

    @property
    def conv(self) -> frozenset:
        """The conversation this act belongs to: the pair of agents."""
        return frozenset((self.sender, self.receiver))


@dataclass
class Trace:
    name: str
    source: str                  # "harness", "society" or "unknown"
    trace_path: str              # where the original trace came from
    reference_week: Optional[str]
    turns: List[dict]
    acts: List[Act] = field(default_factory=list)

    def agents(self) -> List[str]:
        names = {t["sender"] for t in self.turns} | {t["receiver"] for t in self.turns}
        return sorted(names)

    def conversations(self) -> List[frozenset]:
        seen = []
        for t in self.turns:
            pair = frozenset((t["sender"], t["receiver"]))
            if pair not in seen:
                seen.append(pair)
        return seen


def trace_from_doc(doc: dict, name: str) -> Trace:
    trace = Trace(
        name=name,
        source=SOURCES.get(doc.get("format"), "unknown"),
        trace_path=doc.get("trace", ""),
        reference_week=doc.get("reference_week"),
        turns=doc.get("turns", []),
    )
    for turn in trace.turns:
        for i, a in enumerate(turn.get("acts", [])):
            # Drop unreadable slots and date-only placeholders (00:00 with no end), which the
            # translator uses when a message names a day but no time.
            parsed = [s for s in (parse_slot(x) for x in a.get("slots", []))
                      if s is not None and not (s.start == 0 and s.end is None)]
            trace.acts.append(Act(
                turn_id=turn["turn_id"],
                act_id=a.get("id") or f"T{turn['turn_id']}.{i + 1}",
                sender=turn["sender"],
                receiver=turn["receiver"],
                performative=a["performative"],
                action=a.get("action"),
                claim=a.get("claim"),
                meeting=a.get("meeting"),
                slots=parsed,
                status=a.get("status", "ok"),
            ))
    return trace


def load_trace(path: Path) -> Trace:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    name = Path(path).name.removesuffix(".acl.json")
    return trace_from_doc(doc, name)
