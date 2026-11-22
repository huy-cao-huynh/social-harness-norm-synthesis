"""Step 2: LLM FIPA-ACL labelling via `claude -p`, plus translation-only validation.

Pipeline:
  1. Label turns in sequential batches. Each call sees the conversation up to the end of
     its batch (never later turns), rendered compactly, and labels only its own batch;
     earlier acts are listed for consistency.
  2. Validate the translation's FORM (validator.py) -- never the agents' behaviour.
  3. Retry once for turns with form errors.
  4. Acts still failing are marked `untranslatable`. Code never rewrites a label.
  5. Apply documented format rules deterministically (single-zone tz fill), logged in
     meta.normalization.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import ontology as O
from .schema import SCHEMA
from .validator import act_id, format_slot, parse_slot, validate

# Fallback only: run_translate.infer_reference_week picks the week per trace.
REFERENCE_WEEK = "2026-08-10"
DEFAULT_BATCH = 12
# Pinned (not the "sonnet" alias) so outputs stay reproducible when the alias moves.
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"


# --------------------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------------------
def _table(d: Dict[str, str]) -> str:
    return "\n".join(f'- "{k}": {v}' for k, v in d.items())


SYSTEM_TEMPLATE = """You translate multi-agent meeting-scheduling conversations into FIPA ACL speech acts.
Your output is research data. Translate faithfully what each message SAYS, even when the
agents are wrong, inconsistent, or contradict earlier turns -- never correct or smooth
over agent mistakes. When you cannot tell, say so: an honest "ambiguous" is far better
than a confident guess.

# Task
Split each turn under "Turns to label" into its atomic speech acts (a turn that accepts a
slot AND asks for the invite = accept-proposal + request). Use the conversation so far as context
to resolve references like "that slot", "it", "the invite", but label only the requested
turns.
Turns are written as "[turn_id] sender -> receiver: message", separated by blank lines;
the message text is verbatim and may span several lines.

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
  Listing slots AND asking the receiver to pick, choose or book one of them ("I'm free
  Mon 10:00 or Tue 14:00 -- which works best?") = propose with those slots, even when
  phrased as availability. Stating free time without asking the receiver to pick = inform.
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
Each slot is ONE string "START[/END][ TZ]":
- START = "YYYY-MM-DDTHH:MM". Weekdays map to dates through the reference week given in
  the user message; year 2026 if omitted; "next week" and bare weekdays mean the
  reference week.
- END = only if THIS message states an end time or a duration (end = start + duration):
  "/HH:MM" when on the same day as START, else "/YYYY-MM-DDTHH:MM". Otherwise leave END
  off -- do not carry an end over from other slots or earlier turns, and do not flag a
  missing end as ambiguous.
- TZ = the zone exactly as written in this message ("PT", "UTC"), after one space; if the
  message writes a single zone once, it applies to every slot in the message; leave TZ
  off if no zone is written.
- Examples: "2026-08-11T14:00/15:00 PT", "2026-08-11T14:00",
  "2026-08-11T23:00/2026-08-12T01:00 UTC".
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

# Output format
Answer only in the required JSON format. To keep it short, OMIT any field whose value
would be null or empty (secondary, meeting, action, claim, reason, no_act_reason, and
slots when []): an omitted field means null ([] for slots). Always give performative and
status, and give acts even when it is [].
"""

USER_TEMPLATE = """{retry_block}# Reference week
Starts Monday {ref_week}: Mon={mon}, Tue={tue}, Wed={wed}, Thu={thu}, Fri={fri}, Sat={sat}, Sun={sun}.

# Conversation so far (context; ends with the turns to label)
{trace}

# Already-labelled acts in earlier turns
{prior}

# Turns to label
{targets}
"""

RETRY_BLOCK = """# RETRY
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


def _name(agent: str) -> str:
    return agent[len("agent:"):] if agent.startswith("agent:") else agent


def render_turns(turns: List[dict]) -> str:
    """Compact prompt rendering: "[id] sender -> receiver: text", blank line between turns.

    Prompt-only: raw_text is passed verbatim; timestamps and the "agent:" prefix are
    omitted. Output assembly reads the original turn dicts, so nothing is lost there.
    """
    def line(t: dict) -> str:
        rcv = t["receiver"]
        rcv = ",".join(_name(r) for r in rcv) if isinstance(rcv, list) else _name(rcv)
        return f"[{t['turn_id']}] {_name(t['sender'])} -> {rcv}: {t['raw_text']}"
    return "\n\n".join(line(t) for t in turns)


def build_system_prompt() -> str:
    """The fixed instructions. Identical for every call and every trace (the reference
    week lives in the user message), so the model's prompt cache can reuse it."""
    return SYSTEM_TEMPLATE.format(performatives=_table(O.PERFORMATIVES),
                                  actions=_table(O.ACTIONS), claims=_table(O.CLAIMS))


SYSTEM_PROMPT = build_system_prompt()

_OPTIONAL_ACT_FIELDS = ("secondary", "meeting", "action", "claim", "reason")


def expand_turn(lt: dict) -> dict:
    """Slim LLM output -> full internal shape: omitted fields become None (slots []),
    slot strings become {start, end, tz} dicts."""
    acts = []
    for a in lt.get("acts") or []:
        full = {k: a.get(k) for k in _OPTIONAL_ACT_FIELDS}
        full.update(performative=a["performative"], status=a.get("status", "ok"),
                    slots=[parse_slot(s) for s in a.get("slots") or []])
        acts.append(full)
    return {"turn_id": lt["turn_id"], "acts": acts, "no_act_reason": lt.get("no_act_reason")}


def slim_turn(lt: dict) -> dict:
    """Inverse of expand_turn, used to show a previous answer back in the retry prompt."""
    acts = []
    for a in lt["acts"]:
        out = {"performative": a["performative"]}
        out.update({k: a[k] for k in _OPTIONAL_ACT_FIELDS if a.get(k) is not None})
        if a.get("slots"):
            out["slots"] = [format_slot(s) for s in a["slots"]]
        out["status"] = a["status"]
        acts.append(out)
    out = {"turn_id": lt["turn_id"], "acts": acts}
    if lt.get("no_act_reason"):
        out["no_act_reason"] = lt["no_act_reason"]
    return out


def build_prompt(turns: List[dict], target_ids: List[int], labelled: Dict[int, dict],
                 ref_week: str = REFERENCE_WEEK, retry: Optional[dict] = None) -> str:
    """The per-call user message (the instructions are in SYSTEM_PROMPT)."""
    wanted = set(target_ids)
    retry_block = ""
    if retry:
        previous = [slim_turn(lt) for lt in retry["previous"]]
        retry_block = RETRY_BLOCK.format(previous=json.dumps(previous, ensure_ascii=False),
                                         errors="\n".join(retry["errors"]))
    return USER_TEMPLATE.format(
        ref_week=ref_week,
        retry_block=retry_block,
        trace=render_turns([t for t in turns if t["turn_id"] <= max(target_ids)]),
        prior=_prior_summary(labelled, min(target_ids)),
        targets=render_turns([t for t in turns if t["turn_id"] in wanted]),
        **_week_days(ref_week),
    )


# --------------------------------------------------------------------------------------
# LLM call
# --------------------------------------------------------------------------------------
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def call_claude(prompt: str, model: Optional[str] = None, effort: Optional[str] = None,
                timeout: int = 1800) -> dict:
    # Minimal context: our instructions as the system prompt (replacing Claude Code's), no tools, no MCP
    # servers, no saved session, and an empty cwd so no CLAUDE.md / project memory loads.
    # (--bare would do this too, but it requires ANTHROPIC_API_KEY, not subscription auth.)
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--tools", "", "--system-prompt", SYSTEM_PROMPT, "--strict-mcp-config",
           "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    with tempfile.TemporaryDirectory(prefix="fipa-claude-") as cwd:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout[:2000]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude -p returned an error: {envelope.get('result')}")
    out = envelope.get("structured_output")
    if out is None:
        out = json.loads(envelope["result"])
    meta = {k: envelope.get(k) for k in ("session_id", "total_cost_usd", "duration_ms", "num_turns")}
    usage = envelope.get("usage") or {}
    meta["usage"] = {k: usage.get(k) or 0 for k in USAGE_KEYS}
    meta["prompt_chars"] = len(prompt)  # user message only; SYSTEM_PROMPT is fixed
    meta["models"] = sorted(envelope.get("modelUsage") or {})
    return {"labels": out, "meta": meta}


def _label(turns, target_ids, labelled, model, ref_week, calls, retry=None, effort=None) -> None:
    res = call_claude(build_prompt(turns, target_ids, labelled, ref_week, retry), model=model, effort=effort)
    calls.append({**res["meta"], "turns": target_ids, "retry": bool(retry)})
    wanted = set(target_ids)
    for lt in res["labels"]["turns"]:
        if lt["turn_id"] in wanted:
            labelled[lt["turn_id"]] = expand_turn(lt)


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


def translate(turns: List[dict], model: Optional[str] = DEFAULT_MODEL, ref_week: str = REFERENCE_WEEK,
              batch_size: int = DEFAULT_BATCH, retry: bool = True,
              effort: Optional[str] = DEFAULT_EFFORT) -> dict:
    labelled: Dict[int, dict] = {}
    calls: List[dict] = []
    ids = [t["turn_id"] for t in turns]
    for i in range(0, len(ids), batch_size):
        _label(turns, ids[i:i + batch_size], labelled, model, ref_week, calls, effort=effort)

    act_errors, turn_errors = validate(list(labelled.values()), turns)
    log = {"first_pass_errors": _error_lines(act_errors, turn_errors)}
    failing = log["first_pass_errors"]
    if retry and failing:
        fail_ids = sorted(failing)
        for i in range(0, len(fail_ids), batch_size):
            chunk = fail_ids[i:i + batch_size]
            _label(turns, chunk, labelled, model, ref_week, calls,
                   retry={"previous": [labelled[t] for t in chunk if t in labelled],
                          "errors": [e for t in chunk for e in failing[t]]}, effort=effort)
        act_errors, turn_errors = validate(list(labelled.values()), turns)
    log["final_errors"] = _error_lines(act_errors, turn_errors)
    normalization = {"tz_filled": normalize_tz(labelled)}

    assembled = _assemble(turns, labelled, act_errors, turn_errors)
    cost = sum((c.get("total_cost_usd") or 0) for c in calls)
    usage = {k: sum(c["usage"][k] for c in calls) for k in USAGE_KEYS}
    return {"turns": assembled, "meta": {"stats": _stats(assembled), "validation": log,
                                         "normalization": normalization,
                                         "model": model, "effort": effort,
                                         "calls": calls, "total_cost_usd": round(cost, 4),
                                         "total_usage": usage}}
