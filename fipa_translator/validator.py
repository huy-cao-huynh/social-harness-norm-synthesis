"""Translation-only checks. Never checks whether the AGENTS behaved sensibly.

Checks only that the translation is well-formed:
  * every input turn is labelled exactly once (no missing, duplicate or invented turns)
  * a turn has acts XOR a no_act_reason
  * slot timestamps are real calendar dates/times
  * a non-ok status gives a reason; secondary differs from the primary performative

Deliberately NOT checked (evaluator territory): reply order, protocol conformance,
whether slots are sensible (e.g. end before start), whether a claim is true, etc.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Optional


def act_id(turn_id: int, index: int) -> str:
    return f"T{turn_id}.{index + 1}"


def _valid_ts(ts: Optional[str]) -> bool:
    try:
        datetime.strptime(ts, "%Y-%m-%dT%H:%M")
        return True
    except (TypeError, ValueError):
        return False


def check_act(act: dict) -> List[str]:
    errs = []
    for i, s in enumerate(act.get("slots") or []):
        if not _valid_ts(s.get("start")):
            errs.append(f"slots[{i}].start: not a valid date/time: {s.get('start')!r}")
        if s.get("end") is not None and not _valid_ts(s["end"]):
            errs.append(f"slots[{i}].end: not a valid date/time: {s.get('end')!r}")
    if act["status"] != "ok" and not (act.get("reason") or "").strip():
        errs.append(f"reason: required when status is {act['status']}")
    if act.get("secondary") is not None and act["secondary"] == act["performative"]:
        errs.append("secondary: must differ from the primary performative")
    return errs


def validate(llm_turns: List[dict], input_turns: List[dict]):
    """Returns (act_errors: {act_id: [..]}, turn_errors: {turn_id: [..]})."""
    by_id: Dict[int, List[dict]] = {}
    for lt in llm_turns:
        by_id.setdefault(lt["turn_id"], []).append(lt)
    input_ids = {t["turn_id"] for t in input_turns}

    turn_errors: Dict[int, List[str]] = {}
    act_errors: Dict[str, List[str]] = {}
    for extra in sorted(set(by_id) - input_ids):
        turn_errors.setdefault(extra, []).append("turn_id does not exist in the input trace")
    for turn in input_turns:
        tid = turn["turn_id"]
        got = by_id.get(tid, [])
        if not got:
            turn_errors.setdefault(tid, []).append("turn missing from output")
            continue
        if len(got) > 1:
            turn_errors.setdefault(tid, []).append("turn labelled more than once")
        lt = got[0]
        if not lt["acts"] and not (lt.get("no_act_reason") or "").strip():
            turn_errors.setdefault(tid, []).append("no acts and no no_act_reason")
        if lt["acts"] and lt.get("no_act_reason"):
            turn_errors.setdefault(tid, []).append("has acts but also a no_act_reason")
        for i, act in enumerate(lt["acts"]):
            errs = check_act(act)
            if errs:
                act_errors[act_id(tid, i)] = errs
    return act_errors, turn_errors


_SLOT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?:/((?:\d{4}-\d{2}-\d{2}T)?\d{2}:\d{2}))?(?: (\S.*))?$")


def parse_slot(text: str) -> dict:
    """Inverse of format_slot: '2026-08-10T14:00/15:00 PT' -> {'start', 'end', 'tz'}.

    A string that does not match is kept whole as `start`, so check_act reports it as an
    invalid date/time (and the turn is retried) instead of the parser guessing.
    """
    m = _SLOT_RE.match(text.strip())
    if not m:
        return {"start": text, "end": None, "tz": None}
    start, end, tz = m.groups()
    if end and len(end) == 5:  # bare HH:MM = same day as start
        end = start[:11] + end
    return {"start": start, "end": end, "tz": tz}


def format_slot(slot: dict) -> str:
    """{'start': '2026-08-10T14:00', 'end': '2026-08-10T15:00', 'tz': 'PT'} -> '2026-08-10T14:00/15:00 PT'."""
    s = slot["start"]
    end = slot.get("end")
    if end:
        s += "/" + (end[11:] if end[:10] == slot["start"][:10] else end)
    if slot.get("tz"):
        s += " " + slot["tz"]
    return s
