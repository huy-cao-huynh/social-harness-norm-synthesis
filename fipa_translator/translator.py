"""Step 2: LLM FIPA-ACL labelling via `claude -p`, plus translation-only validation.

Pipeline:
  1. Label turns in sequential batches. Every call sees the WHOLE trace as context but
     only labels its own batch; earlier acts are listed for consistency.
  2. Validate the translation's FORM (validator.py) -- never the agents' behaviour.
  3. Retry once for turns with form errors.
  4. Acts still failing are marked `untranslatable`. Code never rewrites a label.
  5. Apply documented format rules deterministically (single-zone tz fill), logged in
     meta.normalization.
"""
from __future__ import annotations

import json
import subprocess
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import ontology as O
from .schema import SCHEMA
from .validator import act_id, format_slot, validate

# Correct for society-traces only; social-harness runs mean 2026-09-07.
# See "Known issues" in README.md.
REFERENCE_WEEK = "2026-08-10"
DEFAULT_BATCH = 12


# --------------------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------------------
def _table(d: Dict[str, str]) -> str:
    return "\n".join(f'- "{k}": {v}' for k, v in d.items())


PROMPT_TEMPLATE = """You translate multi-agent meeting-scheduling conversations into FIPA ACL speech acts.
Your output is research data. Translate faithfully what each message SAYS, even when the
agents are wrong, inconsistent, or contradict earlier turns -- never correct or smooth
over agent mistakes. When you cannot tell, say so: an honest "ambiguous" is far better
than a confident guess.

# Task
Split each turn under "Turns to label" into its atomic speech acts (a turn that accepts a
slot AND asks for the invite = accept-proposal + request). Use the full trace as context
to resolve references like "that slot", "it", "the invite", but label only the requested
turns.

# Fields per act
performative -- one of the 22 FIPA ACL performatives:
{performatives}

Tie-breaks:
- accept-proposal accepts someone's PROPOSAL (a slot they offered); agree commits the
  speaker to an ACTION someone requested.
- reject-proposal declines a proposal; refuse declines to PERFORM an action.
- confirm/disconfirm only when the receiver asked or was evidently unsure/wrong; else inform.
- query-if = yes/no question; query-ref = wh-question; cfp = asks the receiver to propose
  times/terms.
- propose offers slot(s) for a meeting; merely stating free time is inform (claim "free").
- FIPA has no "promise": an unprompted "I'll do X" is inform with claim "planned"; "I'll do
  X" in reply to a request is agree.
- cancel = withdrawing the speaker's own earlier request only.
- Prefer common performatives; use inform-if, propagate, proxy, request-whenever only when
  the message clearly matches their definition.

secondary -- optional second performative for the SAME content (null otherwise):
- performative (primary) = what the speaker wants the receiver to do or respond to (the
  act's function). secondary = the literal form of the words, when it differs.
  "Would Mon 14:00 work for you?" -> primary propose, secondary query-if.
  "Would you be able to move M1?" -> primary request, secondary query-if.
  "Accepted." in reply to "please accept" -> primary inform (claim done), secondary agree.
- Also use secondary when you are genuinely unsure between two performatives for a single
  function; then set status "ambiguous" and explain in reason.
- Different content = separate acts, not a secondary ("Tue works. Please send the invite"
  = accept-proposal act + request act).
- At most one secondary; never the same as the primary; null if the message does one thing.

meeting -- the meeting the act is about. If the speaker says a slot is taken BY a specific
meeting ("Tue 14:00 is booked for Ben's meeting"), use that meeting, not the one being
negotiated. Otherwise the meeting being discussed. Use the code the speaker uses
("[M1]" -> "M1"); if no code, the title as the speaker states it; if the speaker refers
indirectly ("it", "the invite"), the meeting that reference points to in earlier turns;
null if no meeting.

slots -- the time slot(s) the act is about, in the speaker's order (preferred first).
{{start, end, tz}}: "YYYY-MM-DDTHH:MM". The reference week starts Monday {ref_week}:
Mon={mon}, Tue={tue}, Wed={wed}, Thu={thu}, Fri={fri}, Sat={sat}, Sun={sun}; year 2026 if
omitted; "next week" and bare weekdays mean the reference week. end: only if THIS message
states an end time or a duration (end = start + duration); otherwise null -- do not carry
an end over from other slots or earlier turns, and do not flag a null end as ambiguous.
tz = the zone exactly as written in this message ("PT", "UTC"); if the message writes a
single zone once, it applies to every slot in the message; null if no zone is written.
Record only slots the message actually names. Do not expand "all other slots", "every
other hour" or similar into explicit ranges; leave slots [] and, if the act's meaning
depends on that, mark it ambiguous. [] if no slot.
Every act lists the slot(s) IT is about, even if a sibling act in the same turn already
lists them ("Tue 14:00 works. Please send the invite" -> both the accept-proposal and the
request carry Tue 14:00).
All alternative slots offered for the same meeting in one turn go in ONE propose act, in
the speaker's order of preference (preferred first, backups after).

action -- the calendar action the act is about, or null:
{actions}

claim -- for inform-type acts (inform, confirm, disconfirm, inform-ref, failure), what the
speaker asserts; null otherwise or if none applies:
{claims}

status and reason describe ONLY your uncertainty about the translation. Never mark an act
ambiguous, and never comment in reason, because the agent is wrong, inconsistent with
earlier turns, claims something false, or behaves oddly -- translate what was said; judging
the agents is someone else's job.
status -- "ok" if the act is clearly determined by the text. A message that does two
things (primary + secondary) is NOT ambiguous by itself.
"ambiguous" if you are genuinely unsure: which performative fits a single function (put
the other in secondary), which meeting, or which slot. Give your best label and explain
in reason.
"untranslatable" if no performative fits; explain in reason.
reason -- null when status is ok.

# Rules
- Exactly one entry per requested turn, with its turn_id, in order.
- Turns with no communicative content (pure thanks, greetings, emoji): acts = [] and
  no_act_reason saying why. Otherwise no_act_reason = null.
- Never add information that is not in the message or recoverable from earlier turns.
- Each act must correspond to something the speaker explicitly expressed. Do not emit acts
  for implications or consequences of what was said (e.g. "Accepted, it's on my calendar"
  is one inform about accept_invite, not an extra inform that the slot is busy).
{retry_block}
# Full trace (context)
{trace}

# Already-labelled acts in earlier turns
{prior}

# Turns to label
{targets}
"""

RETRY_BLOCK = """
# RETRY
Your previous output for these turns had FORMAT problems (listed below). Fix only those.
Do not change the translation to make the agents look more consistent.
Previous output:
{previous}
Problems:
{errors}
"""


def _week_days(ref_week: str) -> Dict[str, str]:
    monday = date.fromisoformat(ref_week)
    keys = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    return {k: (monday + timedelta(days=i)).isoformat() for i, k in enumerate(keys)}


def _act_line(aid: str, a: dict) -> str:
    slots = ", ".join(format_slot(s) for s in a.get("slots") or [])
    sec = f"/{a['secondary']}" if a.get("secondary") else ""
    return f"{aid} {a['performative']}{sec} meeting={a.get('meeting')} slots=[{slots}] action={a.get('action')} claim={a.get('claim')}"


def _prior_summary(labelled: Dict[int, dict], before: int) -> str:
    lines = [_act_line(act_id(tid, i), a)
             for tid in sorted(t for t in labelled if t < before)
             for i, a in enumerate(labelled[tid]["acts"])]
    return "\n".join(lines) or "(none)"


def build_prompt(turns: List[dict], target_ids: List[int], labelled: Dict[int, dict],
                 ref_week: str = REFERENCE_WEEK, retry: Optional[dict] = None) -> str:
    wanted = set(target_ids)
    retry_block = ""
    if retry:
        retry_block = RETRY_BLOCK.format(previous=json.dumps(retry["previous"], ensure_ascii=False),
                                         errors="\n".join(retry["errors"]))
    return PROMPT_TEMPLATE.format(
        performatives=_table(O.PERFORMATIVES),
        actions=_table(O.ACTIONS),
        claims=_table(O.CLAIMS),
        ref_week=ref_week,
        retry_block=retry_block,
        trace=json.dumps(turns, indent=1, ensure_ascii=False),
        prior=_prior_summary(labelled, min(target_ids)),
        targets=json.dumps([t for t in turns if t["turn_id"] in wanted], indent=1, ensure_ascii=False),
        **_week_days(ref_week),
    )


# --------------------------------------------------------------------------------------
# LLM call
# --------------------------------------------------------------------------------------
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
    meta = {k: envelope.get(k) for k in ("session_id", "total_cost_usd", "duration_ms")}
    return {"labels": out, "meta": meta}


def _label(turns, target_ids, labelled, model, ref_week, calls, retry=None) -> None:
    res = call_claude(build_prompt(turns, target_ids, labelled, ref_week, retry), model=model)
    calls.append({**res["meta"], "turns": target_ids, "retry": bool(retry)})
    wanted = set(target_ids)
    for lt in res["labels"]["turns"]:
        if lt["turn_id"] in wanted:
            labelled[lt["turn_id"]] = lt


def _error_lines(act_errors, turn_errors) -> Dict[int, List[str]]:
    out: Dict[int, List[str]] = {tid: [f"turn {tid}: {e}" for e in errs] for tid, errs in turn_errors.items()}
    for aid, errs in act_errors.items():
        tid = int(aid[1:].split(".")[0])
        out.setdefault(tid, []).extend(f"{aid}: {e}" for e in errs)
    return out


# --------------------------------------------------------------------------------------
# Deterministic normalization (documented format rules only; every change is logged)
# --------------------------------------------------------------------------------------
def normalize_tz(labelled: Dict[int, dict]) -> Dict[int, dict]:
    """Format rule: one zone written once in a message applies to all its slots.

    Fills tz=None slots only when the turn's slots carry EXACTLY ONE distinct zone; turns
    with zero or several zones are left untouched. Returns {turn_id: {"tz", "filled"}}.
    """
    log: Dict[int, dict] = {}
    for tid, lt in labelled.items():
        slots = [s for a in lt["acts"] for s in a.get("slots") or []]
        zones = {s["tz"] for s in slots if s.get("tz")}
        if len(zones) != 1:
            continue
        zone = zones.pop()
        missing = [s for s in slots if not s.get("tz")]
        for s in missing:
            s["tz"] = zone
        if missing:
            log[tid] = {"tz": zone, "filled": len(missing)}
    return log


# --------------------------------------------------------------------------------------
# Assembly
# --------------------------------------------------------------------------------------
def _assemble_act(aid: str, a: dict, errors: List[str]) -> dict:
    status, reason = a["status"], a.get("reason")
    if errors:  # form still invalid after retry: keep the raw labels, flag them
        status = "untranslatable"
        reason = "translation failed format validation: " + "; ".join(errors)
    out = {
        "id": aid,
        "performative": a["performative"],
        "secondary": a.get("secondary"),
        "meeting": a.get("meeting"),
        "slots": [format_slot(s) for s in a.get("slots") or []],
        "action": a.get("action"),
        "claim": a.get("claim"),
        "status": status,
    }
    if status != "ok":
        out["reason"] = reason
    return out


def _assemble(turns, labelled, act_errors, turn_errors) -> List[dict]:
    out = []
    for turn in turns:
        tid = turn["turn_id"]
        entry = {k: turn[k] for k in ("turn_id", "timestamp", "sender", "receiver", "raw_text")}
        lt = labelled.get(tid)
        acts = [] if lt is None else [
            _assemble_act(act_id(tid, i), a, act_errors.get(act_id(tid, i), []))
            for i, a in enumerate(lt["acts"])]
        entry["acts"] = acts
        if not acts and lt is not None and lt.get("no_act_reason"):
            entry["no_act_reason"] = lt["no_act_reason"]
        if turn_errors.get(tid):
            entry["translation_errors"] = turn_errors[tid]
        out.append(entry)
    return out


def _stats(assembled: List[dict]) -> dict:
    acts = [a for t in assembled for a in t["acts"]]
    perf: Dict[str, int] = {}
    for a in acts:
        perf[a["performative"]] = perf.get(a["performative"], 0) + 1
    return {
        "turns": len(assembled),
        "acts": len(acts),
        "no_act_turns": sum(1 for t in assembled if "no_act_reason" in t),
        "turns_with_errors": [t["turn_id"] for t in assembled if t.get("translation_errors")],
        "status": {s: sum(a["status"] == s for a in acts) for s in O.STATUSES},
        "performatives": dict(sorted(perf.items(), key=lambda kv: -kv[1])),
    }


def translate(turns: List[dict], model: Optional[str] = None, ref_week: str = REFERENCE_WEEK,
              batch_size: int = DEFAULT_BATCH, retry: bool = True) -> dict:
    labelled: Dict[int, dict] = {}
    calls: List[dict] = []
    ids = [t["turn_id"] for t in turns]
    for i in range(0, len(ids), batch_size):
        _label(turns, ids[i:i + batch_size], labelled, model, ref_week, calls)

    act_errors, turn_errors = validate(list(labelled.values()), turns)
    log = {"first_pass_errors": _error_lines(act_errors, turn_errors)}
    failing = log["first_pass_errors"]
    if retry and failing:
        fail_ids = sorted(failing)
        for i in range(0, len(fail_ids), batch_size):
            chunk = fail_ids[i:i + batch_size]
            _label(turns, chunk, labelled, model, ref_week, calls,
                   retry={"previous": [labelled[t] for t in chunk if t in labelled],
                          "errors": [e for t in chunk for e in failing[t]]})
        act_errors, turn_errors = validate(list(labelled.values()), turns)
    log["final_errors"] = _error_lines(act_errors, turn_errors)
    normalization = {"tz_filled": normalize_tz(labelled)}

    assembled = _assemble(turns, labelled, act_errors, turn_errors)
    cost = sum((c.get("total_cost_usd") or 0) for c in calls)
    return {"turns": assembled, "meta": {"stats": _stats(assembled), "validation": log,
                                         "normalization": normalization,
                                         "calls": calls, "total_cost_usd": round(cost, 4)}}
