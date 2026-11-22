"""JSON schema for the LLM output (passed to `claude -p --json-schema`).

Kept slim to save output tokens: a slot is one string (the same "START[/END][ TZ]" form the
output files use), and every act field except performative and status may be omitted
(omitted = null, or [] for slots). translator.expand_turn restores the full shape.
"""
from __future__ import annotations

from . import ontology as O

# "2026-08-11T14:00", "2026-08-11T14:00/15:00 PT", "2026-08-11T23:00/2026-08-12T01:00 UTC"
SLOT_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(/(\d{4}-\d{2}-\d{2}T)?\d{2}:\d{2})?( \S.*)?$"


def _obj(props: dict, required: list) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required, "properties": props}


ACT = _obj({
    "performative": {"enum": list(O.PERFORMATIVES)},
    "secondary": {"enum": list(O.PERFORMATIVES)},
    "meeting": {"type": "string"},
    "slots": {"type": "array", "items": {"type": "string", "pattern": SLOT_PATTERN}},
    "action": {"enum": list(O.ACTIONS)},
    "claim": {"enum": list(O.CLAIMS)},
    "status": {"enum": O.STATUSES},
    "reason": {"type": "string"},
}, required=["performative", "status"])

TURN = _obj({
    "turn_id": {"type": "integer"},
    "acts": {"type": "array", "items": ACT},
    "no_act_reason": {"type": "string"},
}, required=["turn_id", "acts"])

SCHEMA = _obj({"turns": {"type": "array", "items": TURN}}, required=["turns"])
