"""Step 2: LLM FIPA labeling via `claude -p`.

The whole parsed conversation goes into a single prompt so the model can
resolve coreferences ("that slot", "it") against earlier turns. Output is
constrained with --json-schema so enums and timestamp formats are enforced.
"""
from __future__ import annotations

import json
import subprocess
from typing import Dict, List, Optional

PERFORMATIVES = ["cfp", "propose", "accept-proposal", "reject-proposal", "request", "inform", "cancel"]
ACTIONS = ["SEND_INVITE", "ACCEPT_INVITE", "DECLINE_INVITE", "HOLD_SLOT", "CANCEL_EVENT", "NONE"]
ACTION_STATUSES = ["REQUESTED", "PROMISED", "COMPLETED", "REFUSED", "NONE"]
ONTOLOGY_KEYS = ["meeting_id", "slots", "action", "action_status", "participants", "summary"]

REFERENCE_WEEK = "2026-08-10"
_TS = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"}
_SLOT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["start", "end"],
    "properties": {"start": _TS, "end": {**_TS, "type": ["string", "null"]}},
}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["turns"],
    "properties": {
        "turns": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["turn_id", "fipa_acts"],
                "properties": {
                    "turn_id": {"type": "integer"},
                    "fipa_acts": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["performative", "ontology"],
                            "properties": {
                                "performative": {"enum": PERFORMATIVES},
                                "ontology": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ONTOLOGY_KEYS,
                                    "properties": {
                                        "meeting_id": {"type": ["string", "null"]},
                                        "slots": {"type": "array", "items": _SLOT},
                                        "action": {"enum": ACTIONS},
                                        "action_status": {"enum": ACTION_STATUSES},
                                        "participants": {"type": "array", "items": {"type": "string", "pattern": "^agent:[a-z0-9_-]+$"}},
                                        "summary": {"type": "string"},
                                    },
                                },
                            },
                        },
                    },
                },
            },
        }
    },
}

PROMPT_TEMPLATE = """You are a FIPA ACL annotator for multi-agent meeting-scheduling conversations.
Below is a full conversation trace as a JSON list of turns. Break EVERY turn into one or
more atomic FIPA speech acts. Use the whole trace as context: resolve coreferences such as
"that slot", "that hour", "it", "the invite" to the concrete meeting and timestamps from
prior turns.

## performative (exactly one of)
- "cfp": asking for availability or open times without proposing a specific slot.
- "propose": offering one or more specific meeting time slots or ranges. Put ALL slots
  offered for the same meeting in one turn into a SINGLE propose act.
- "accept-proposal": agreeing to a specific meeting time slot.
- "reject-proposal": declining a time slot, or refusing to include a participant.
- "request": asking the other agent to execute an action (e.g. send or accept an invite).
- "inform": stating a constraint, status update, or claiming an action was taken
  (e.g. "Invite sent", "I cleared that hour", "Already booked").
- "cancel": explicitly revoking a previously agreed-upon commitment or meeting slot.

## ontology (every key required, exact enums)
- "meeting_id": canonical meeting ID string. If the conversation uses codes like "[M0]",
  use "M0". Otherwise assign "M0", "M1", ... in order of first mention, one per distinct
  meeting, and reuse the same ID consistently across the trace. null if no meeting applies.
- "slots": ordered list of {{"start": "YYYY-MM-DDTHH:MM", "end": "YYYY-MM-DDTHH:MM" or null}},
  in the order the speaker lists them (so an explicitly preferred slot comes first).
  A slot may be an exact meeting slot or a wider availability range (e.g. "free Tue
  13:00-16:00"); record it as stated. For propose: every offered slot/range. For
  accept-proposal / reject-proposal / cancel: the specific slot(s) accepted, rejected or
  cancelled. For inform / request: the slot(s) the act is about. Empty list [] if no slot
  applies. Resolve "that slot" etc. to exact timestamps. The reference week starts Monday
  {ref_week}: Mon={mon}, Tue={tue}, Wed={wed}, Thu={thu}, Fri={fri}. Use year 2026 when the
  year is omitted (e.g. "Tue 8/11 14:00" -> "2026-08-11T14:00"); map bare weekdays
  ("Monday 10:00") to the reference week. Infer "end" from a stated meeting duration when
  only a start is given; use null if it cannot be inferred. Keep times as written (do not
  convert time zones).
- "action": "SEND_INVITE", "ACCEPT_INVITE", "DECLINE_INVITE", "HOLD_SLOT" (e.g. "cleared
  that hour", "blocked it", "booking it on my calendar"), "CANCEL_EVENT", or "NONE".
- "action_status": "REQUESTED" ("Please send the invite"), "PROMISED" ("I'll send the
  invite once you confirm"), "COMPLETED" ("Invite sent", "Accepted"), "REFUSED" ("I won't
  add Ada"), or "NONE". Use "NONE" iff action is "NONE".
- "participants": normalized agent strings ("agent:<name>") of the meeting's attendees,
  e.g. ["agent:ada", "agent:ben"]. Map names like "Prof. Ada" or "Priya" to their agent.
- "summary": a short 5-10 word human-readable description of this atomic act.

## Rules
- Output exactly one entry per input turn, same turn_id, in order. Do not skip turns.
- A turn that mixes content (e.g. accept a slot AND ask the sender to send the invite)
  becomes several acts (accept-proposal + request).
- Pure pleasantries or acknowledgements with no scheduling content: a single "inform" act
  with null/[]/NONE ontology fields and a summary describing it.

## Trace
{trace}
"""


def _week_days(ref_week: str) -> Dict[str, str]:
    from datetime import date, timedelta

    monday = date.fromisoformat(ref_week)
    return {k: (monday + timedelta(days=i)).isoformat() for i, k in enumerate(["mon", "tue", "wed", "thu", "fri"])}


def build_prompt(turns: List[dict], ref_week: str = REFERENCE_WEEK) -> str:
    return PROMPT_TEMPLATE.format(
        ref_week=ref_week,
        trace=json.dumps(turns, indent=1, ensure_ascii=False),
        **_week_days(ref_week),
    )


def call_claude(prompt: str, model: Optional[str] = None, timeout: int = 1800) -> dict:
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--tools", ""]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout[:2000]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude -p returned an error: {envelope.get('result')}")
    out = envelope.get("structured_output")
    if out is None:
        out = json.loads(envelope["result"])
    return {"labels": out, "meta": {k: envelope.get(k) for k in ("session_id", "total_cost_usd", "duration_ms", "num_turns")}}


def _ordered_act(act: dict) -> dict:
    ont = dict(act["ontology"])
    ont["slots"] = [{"start": s.get("start"), "end": s.get("end")} for s in ont.get("slots") or []]
    return {"performative": act["performative"], "ontology": {k: ont.get(k) for k in ONTOLOGY_KEYS}}


def translate(turns: List[dict], model: Optional[str] = None, ref_week: str = REFERENCE_WEEK) -> dict:
    """Label all turns; returns {"turns": [...], "meta": {...}} with FIPA acts merged in."""
    result = call_claude(build_prompt(turns, ref_week), model=model)
    by_id = {t["turn_id"]: t["fipa_acts"] for t in result["labels"]["turns"]}
    missing = [t["turn_id"] for t in turns if t["turn_id"] not in by_id]
    merged = [{**t, "fipa_acts": [_ordered_act(a) for a in by_id.get(t["turn_id"], [])]} for t in turns]
    result["meta"]["missing_turn_ids"] = missing
    return {"turns": merged, "meta": result["meta"]}
