"""JSON schema for the LLM output (passed to `claude -p --json-schema`)."""
from __future__ import annotations

from . import ontology as O

LOCAL_TS = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


SLOT = _obj({
    "start": {"type": "string", "pattern": LOCAL_TS},
    "end": {"type": ["string", "null"], "pattern": LOCAL_TS},
    "tz": {"type": ["string", "null"]},
})

ACT = _obj({
    "performative": {"enum": list(O.PERFORMATIVES)},
    "meeting": {"type": ["string", "null"]},
    "slots": {"type": "array", "items": SLOT},
    "action": {"enum": list(O.ACTIONS) + [None]},
    "claim": {"enum": list(O.CLAIMS) + [None]},
    "secondary": {"enum": list(O.PERFORMATIVES) + [None]},
    "status": {"enum": O.STATUSES},
    "reason": {"type": ["string", "null"]},
})

TURN = _obj({
    "turn_id": {"type": "integer"},
    "acts": {"type": "array", "items": ACT},
    "no_act_reason": {"type": ["string", "null"]},
})

SCHEMA = _obj({"turns": {"type": "array", "items": TURN}})
