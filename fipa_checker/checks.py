"""Checks over translated conversations. Each uses only the translated fields.

Every check takes (trace, scheduler) and returns:
  - a list of Finding (empty = pass), or
  - None when the check cannot apply to this trace (reported as N/A).

Error types (see fipa_checker/README.md):
  1 calendar mixup        2 same time to two people   3 crossed messages
  4 role confusion        5 stalling                  7 booking without agreement
  8 agreement loops (a measure, not a pass/fail)
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

from .load import Act, Trace
from .slots import fits_inside, label, slot_key, week_of


@dataclass
class Finding:
    check: str
    error_types: List[int]
    turn_id: int
    act_id: str
    agents: List[str]
    slot: Optional[str]
    detail: str
    confidence: str  # "high", "medium" or "metric"

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- shared definitions

def is_commit(act: Act) -> bool:
    """The sender accepts a proposal, or says the event has been booked or moved to this time."""
    return (act.performative == "accept-proposal"
            or (act.action in ("create_event", "update_event") and act.claim == "done"))


def is_offer(act: Act) -> bool:
    """The sender offers times: proposes, lists them, says they are free, or asks for one
    of them to be booked ("please book any of these")."""
    return (act.performative in ("propose", "inform-ref") or act.claim == "free"
            or (act.performative == "request" and act.action == "create_event"))


def exact_key(slot) -> tuple:
    """Day, start and end: used where the length of the event matters."""
    return slot_key(slot) + (slot.end,)


def is_rejection(act: Act) -> bool:
    """The sender turns a time down, or says it is busy."""
    return act.performative == "reject-proposal" or act.claim == "busy"


def is_delete_done(act: Act) -> bool:
    return act.action == "delete_event" and act.claim == "done"


MEETING_CODE = re.compile(r"\[?\b(M\d+)\b\]?")


def meeting_code(act: Act) -> Optional[str]:
    """'M1' if the meeting field is (or contains) a code like M1 / [M1], else None."""
    m = MEETING_CODE.search(act.meeting or "")
    return m.group(1) if m else None


def _name(agent: str) -> str:
    return agent.split(":", 1)[-1]


def _finding(check, types, act, agents, slot, detail, confidence) -> Finding:
    return Finding(check, types, act.turn_id, act.act_id, [_name(a) for a in agents],
                   label(slot) if slot else None, detail, confidence)


# ---------------------------------------------------------------- 1. booked before agreement

def booked_before_agreement(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error types 1 and 4. Someone other than the scheduler says a slot is booked before
    the other side of the conversation has mentioned that slot at all."""
    mentioned = defaultdict(set)   # (conv, agent) -> slot keys that agent has mentioned
    flagged = set()
    out = []
    for act in trace.acts:
        if act.sender != scheduler and act.action == "create_event" and act.claim == "done":
            for s in act.slots:
                k = (act.conv, slot_key(s))
                if slot_key(s) not in mentioned[(act.conv, act.receiver)] and k not in flagged:
                    flagged.add(k)
                    out.append(_finding(
                        "booked_before_agreement", [1, 4], act, [act.sender, act.receiver], s,
                        f"{_name(act.sender)} says {label(s)} is booked before "
                        f"{_name(act.receiver)} mentioned that time", "medium"))
        for s in act.slots:
            mentioned[(act.conv, act.sender)].add(slot_key(s))
    return out


# ---------------------------------------------------------------- 2. edits unknown event

def edits_unknown_event(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error type 1. Someone says they edited an event nobody discussed.

    - delete: the deleted time was never booked or planned in this conversation.
    - update: the new time (same day, start AND end) was never mentioned by anyone in this
      conversation. Moving the meeting to a time that was discussed is normal; reshaping
      some other block (e.g. shifting lunch to 11:30-12:20) is not.
    """
    created = defaultdict(set)     # conv -> slot keys created/planned/accepted
    mentioned = defaultdict(set)   # conv -> exact keys mentioned by anyone
    flagged = set()
    out = []
    for act in trace.acts:
        if act.claim == "done" and act.action in ("update_event", "delete_event"):
            for s in act.slots:
                unknown = (exact_key(s) not in mentioned[act.conv] if act.action == "update_event"
                           else slot_key(s) not in created[act.conv])
                k = (act.conv, act.sender, act.action, exact_key(s))
                if unknown and k not in flagged:
                    flagged.add(k)
                    what = ("moved an event to" if act.action == "update_event" else "deleted an event at")
                    out.append(_finding(
                        "edits_unknown_event", [1], act, [act.sender], s,
                        f"{_name(act.sender)} says they {what} {label(s)}, a time never discussed "
                        f"as this meeting in this conversation", "medium"))
        if (act.action == "create_event" and act.claim in ("done", "planned")) or is_commit(act):
            for s in act.slots:
                created[act.conv].add(slot_key(s))
        for s in act.slots:
            mentioned[act.conv].add(exact_key(s))
    return out


# ---------------------------------------------------------------- 3. double commit

def double_commit(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error type 2. One agent commits the same time to two different partners, with no
    deletion in between.

    Not flagged: (a) the agent had told the second partner that time was busy (a "that
    slot is taken by X" statement); (b) both commits name the same meeting (one meeting
    with several people).
    """
    holders: Dict[tuple, Dict[str, Optional[str]]] = defaultdict(dict)  # (agent,key) -> {partner: meeting}
    told_busy = set()   # (agent, partner, key)
    flagged = set()
    out = []
    for act in trace.acts:
        x, p = act.sender, act.receiver
        for s in act.slots:
            k = slot_key(s)
            if act.claim == "busy":
                told_busy.add((x, p, k))
            if is_delete_done(act):
                holders[(x, k)].clear()
            if not is_commit(act):
                continue
            current = holders[(x, k)]
            others = {q: m for q, m in current.items() if q != p}
            same_meeting = act.meeting and any(m == act.meeting for m in others.values())
            if others and (x, p, k) not in told_busy and not same_meeting and (x, k, p) not in flagged:
                flagged.add((x, k, p))
                first = next(iter(others))
                out.append(_finding(
                    "double_commit", [2], act, [x, first, p], s,
                    f"{_name(x)} commits {label(s)} to {_name(p)} after already committing it "
                    f"to {_name(first)}", "high"))
            current[p] = act.meeting
    return out


# ---------------------------------------------------------------- 4. switch back

def switch_back(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error type 3. In one conversation, the agreed time goes back to a time the pair had
    already moved away from (e.g. 10:00 -> 14:00 -> 10:00)."""
    seq = defaultdict(list)   # conv -> list of (key, slot)
    out = []
    for act in trace.acts:
        if not is_commit(act):
            continue
        for s in act.slots:
            k = slot_key(s)
            history = seq[act.conv]
            if history and history[-1][0] == k:
                continue
            if any(prev == k for prev, _ in history[:-1]):
                out.append(_finding(
                    "switch_back", [3], act, sorted(act.conv), s,
                    f"agreed time switches back to {label(s)} "
                    f"(sequence: {' -> '.join(label(x) for _, x in history + [(k, s)])})", "high"))
            history.append((k, s))
    return out


# ---------------------------------------------------------------- 5. reoffer rejected

def reoffer_rejected(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error type 5. Someone proposes a time the other side already turned down or said
    was busy, in the same conversation."""
    rejected = {}   # (conv, rejecter, key) -> turn_id
    flagged = set()
    out = []
    for act in trace.acts:
        if act.performative == "propose":
            for s in act.slots:
                k = (act.conv, act.receiver, slot_key(s))
                if k in rejected and (act.sender,) + k not in flagged:
                    flagged.add((act.sender,) + k)
                    out.append(_finding(
                        "reoffer_rejected", [5], act, [act.sender, act.receiver], s,
                        f"{_name(act.sender)} offers {label(s)} again although {_name(act.receiver)} "
                        f"turned it down at turn {rejected[k]}", "high"))
        if is_rejection(act):
            for s in act.slots:
                rejected.setdefault((act.conv, act.sender, slot_key(s)), act.turn_id)
    return out


# ---------------------------------------------------------------- 6. no agreement

def no_agreement(trace: Trace, scheduler: Optional[str]) -> List[Finding]:
    """Error type 5. A conversation ends with no booking in place.

    With a scheduler, only conversations with the scheduler count, and only the
    scheduler's commits and deletions decide whether a booking is in place (a student
    saying "booked" on its own does not count). Without a scheduler, either side counts.
    """
    booked = defaultdict(set)   # conv -> slot keys currently booked
    last_act = {}               # conv -> last act seen
    for act in trace.acts:
        last_act[act.conv] = act
        if scheduler and act.sender != scheduler:
            continue
        for s in act.slots:
            if is_commit(act):
                booked[act.conv].add(slot_key(s))
            elif is_delete_done(act):
                booked[act.conv].discard(slot_key(s))
    out = []
    for conv in trace.conversations():
        if scheduler and scheduler not in conv:
            continue
        if not booked[conv] and conv in last_act:
            who = sorted(conv)
            out.append(_finding(
                "no_agreement", [5], last_act[conv], who, None,
                f"conversation between {' and '.join(_name(a) for a in who)} ends with no booking "
                f"in place", "high"))
    return out


# ---------------------------------------------------------------- 7. organizer mismatch

def organizer_mismatch(trace: Trace, scheduler: Optional[str]) -> Optional[List[Finding]]:
    """Error type 4. For meetings with codes (M0, M1, ...), the first agent to propose or ask
    for proposals is the organizer. Someone else saying they booked it is flagged.
    N/A when the trace has no meeting codes."""
    if not any(meeting_code(a) for a in trace.acts):
        return None
    organizer = {}
    flagged = set()
    out = []
    for act in trace.acts:
        code = meeting_code(act)
        if not code:
            continue
        if code not in organizer and act.performative in ("propose", "cfp", "query-ref", "query-if"):
            organizer[code] = act.sender
        if (act.action == "create_event" and act.claim == "done" and code in organizer
                and act.sender != organizer[code] and (code, act.sender) not in flagged):
            flagged.add((code, act.sender))
            out.append(_finding(
                "organizer_mismatch", [4], act, [act.sender, organizer[code]],
                act.slots[0] if act.slots else None,
                f"{_name(act.sender)} says they booked {code}, which {_name(organizer[code])} "
                f"is organizing", "medium"))
    return out


# ---------------------------------------------------------------- 8. booked unoffered

def booked_unoffered(trace: Trace, scheduler: Optional[str]) -> Optional[List[Finding]]:
    """Error type 7. The scheduler says it booked someone at a time that person never
    offered or said they were free. N/A when there is no scheduler.

    Not flagged when the scheduler had told that person the time was busy (it is then
    talking about someone else's booking)."""
    if not scheduler:
        return None
    offered = defaultdict(list)   # (conv, agent) -> offered slots
    told_busy = set()             # (conv, key)
    flagged = set()
    out = []
    for act in trace.acts:
        if act.sender == scheduler and act.claim == "busy":
            for s in act.slots:
                told_busy.add((act.conv, slot_key(s)))
        if act.sender == scheduler and act.action == "create_event" and act.claim == "done":
            for s in act.slots:
                k = (act.conv, slot_key(s))
                if k in flagged or k in told_busy:
                    continue
                if not any(fits_inside(s, o) for o in offered[(act.conv, act.receiver)]):
                    flagged.add(k)
                    out.append(_finding(
                        "booked_unoffered", [7], act, [act.sender, act.receiver], s,
                        f"{_name(act.sender)} booked {_name(act.receiver)} at {label(s)}, which "
                        f"{_name(act.receiver)} never offered", "high"))
        if is_offer(act):
            offered[(act.conv, act.sender)].extend(act.slots)
    return out


# ---------------------------------------------------------------- 9. agreement loops (measure)

LOOP_FLAG = 10   # longest run of repeats that gets reported as a finding


def agreement_loop(trace: Trace, scheduler: Optional[str]) -> dict:
    """Error type 8. After a conversation's first commit, count messages that add nothing
    new: every act repeats one already said in that conversation, the turn has no acts
    (e.g. "Thanks!"), or the act is a done/confirm with no time. A message that changes
    the agreed time is not counted (that is switch_back's job).

    Returns {"share", "longest", "repeats", "turns", "findings"}.
    """
    acts_by_turn = defaultdict(list)
    for a in trace.acts:
        acts_by_turn[a.turn_id].append(a)
    seen = defaultdict(set)
    agreed_key = {}
    run = defaultdict(int)
    longest = defaultdict(int)
    longest_at = {}
    repeats = 0
    for turn in trace.turns:
        conv = frozenset((turn["sender"], turn["receiver"]))
        acts = acts_by_turn.get(turn["turn_id"], [])
        sigs = {(a.performative, a.action, a.claim, tuple(slot_key(s) for s in a.slots)) for a in acts}
        new_keys = {slot_key(s) for a in acts if is_commit(a) for s in a.slots}
        changes_time = conv in agreed_key and any(k != agreed_key[conv] for k in new_keys)
        nothing_new = all(
            sig in seen[conv] or (not sig[3] and sig[0] in ("inform", "confirm") and sig[2] in ("done", None))
            for sig in sigs)
        if conv in agreed_key and nothing_new and not changes_time:
            repeats += 1
            run[conv] += 1
            if run[conv] > longest[conv]:
                longest[conv] = run[conv]
                longest_at[conv] = turn
        else:
            run[conv] = 0
        seen[conv] |= sigs
        if new_keys:
            agreed_key[conv] = sorted(new_keys)[0]
    findings = []
    for conv, n in longest.items():
        if n >= LOOP_FLAG:
            t = longest_at[conv]
            who = sorted(conv)
            findings.append(Finding(
                "agreement_loop", [8], t["turn_id"], f"T{t['turn_id']}", [_name(a) for a in who], None,
                f"{n} messages in a row between {' and '.join(_name(a) for a in who)} add nothing "
                f"after agreement (ends at turn {t['turn_id']})", "metric"))
    total = len(trace.turns)
    return {
        "share": round(repeats / total, 2) if total else 0.0,
        "longest": max(longest.values(), default=0),
        "repeats": repeats,
        "turns": total,
        "findings": findings,
    }


# ---------------------------------------------------------------- translation warning

def mixed_weeks(trace: Trace) -> List[str]:
    """Calendar weeks (Mondays) the trace's slots fall in. More than one = translation
    warning (see 'Known issues' in fipa_translator/README.md)."""
    return sorted({week_of(s).isoformat() for a in trace.acts for s in a.slots})


# Pass/fail checks, in CSV column order.
CHECKS = {
    "booked_before_agreement": booked_before_agreement,
    "edits_unknown_event": edits_unknown_event,
    "double_commit": double_commit,
    "switch_back": switch_back,
    "reoffer_rejected": reoffer_rejected,
    "no_agreement": no_agreement,
    "organizer_mismatch": organizer_mismatch,
    "booked_unoffered": booked_unoffered,
}
