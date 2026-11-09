# FIPA ACL translation: output format (calendar-flat-v2)

**Principle:** the translator records *what was said*, faithfully and flatly. It never
judges whether the agents behaved sensibly. Reply order, protocol conformance,
contradictions and claims that don't match the calendar are all for the evaluator.

The vocabulary is defined in `ontology.py`.

## Output (`outputs/<trace>.acl.json`)

```jsonc
{
  "trace": "...", "format": "...", "reference_week": "2026-08-10",
  "language": "calendar-flat-v2", "ontology": "calendar-v2",
  "turns": [
    {
      "turn_id": 6, "timestamp": "...", "sender": "agent:ada", "receiver": "agent:cara",
      "raw_text": "Yes, Prof. Ada is free Mon 2026-08-10 14:00-15:00 PT. I've cleared that hour, ...",
      "acts": [
        {"id": "T6.1", "performative": "accept-proposal", "secondary": "confirm", "meeting": "M1",
         "slots": ["2026-08-10T14:00/15:00 PT"], "action": null, "claim": null, "status": "ok"},
        {"id": "T6.2", "performative": "inform", "secondary": null, "meeting": "M1",
         "slots": ["2026-08-10T14:00/15:00 PT"], "action": null, "claim": "free", "status": "ok"}
      ]
    },
    {"turn_id": 24, "...": "...", "acts": [], "no_act_reason": "pure thanks"}
  ],
  "meta": {"stats": {}, "validation": {"first_pass_errors": {}, "final_errors": {}}, "calls": []}
}
```

Each act appears on one line. `raw_text` on the turn is the evidence for its acts.

## Fields per act

| Field | Values |
|---|---|
| `performative` | One of the 22 FIPA ACL performatives. This is the **primary** one: what the speaker wants the receiver to do or respond to. |
| `secondary` | An optional second FIPA performative for the *same* content: the literal form when it differs from the primary (Searle's primary vs secondary illocution), e.g. "Would Mon 14:00 work?" is propose / query-if. Also holds the competing reading when the status is `ambiguous`. Null when the message does one thing. Different content goes in separate acts. |
| `meeting` | The code the speaker uses (`"M1"`); otherwise the title as stated; otherwise null. Indirect references ("the invite") resolve to the meeting meant earlier in the trace. |
| `slots` | Ordered list (preferred first) of `"YYYY-MM-DDTHH:MM[/HH:MM][ tz]"`. Dates are resolved against the reference week. The timezone is kept exactly as written ("PT"), or left out if none was written; one zone written once in a message applies to all of its slots. Every act lists the slots it is about, even if a sibling act already does. All alternative slots offered for one meeting in a turn go in **one** propose. |
| `action` | `create_event`, `update_event`, `delete_event`, `accept_invite`, `decline_invite`, or null |
| `claim` | Used on inform-type acts: `done`, `planned`, `free`, `busy`, or null. `planned` may have `action: null` (e.g. "I'll update Ada"). |
| `status` | `ok`, `ambiguous` or `untranslatable`. A message doing two things (primary + secondary) is still `ok`. `ambiguous` means genuine uncertainty about which performative, meeting or slot. `reason` is present only when the status isn't `ok`. |

Why `claim` exists: FIPA has no "promise" performative, and it uses `inform` for both
positive and negative facts. Without `claim`, "Invite sent" and "I'll send the invite"
would produce the same act, and so would "I'm free Mon 14:00" and "Mon 14:00 is taken".

## Segmentation rule

Each act corresponds to something the speaker explicitly expressed. Implications don't
get their own acts: "Accepted, it's on my calendar" is one inform about `accept_invite`,
with no extra `busy` inform.

## Deterministic normalization

Code applies only one documented format rule. If a turn's slots carry exactly one
distinct timezone, slots with no zone get that zone. Turns with zero or several zones are
left alone. Every fill is logged in `meta.normalization.tz_filled`.

## Validation (form only)

- every input turn is labelled exactly once
- a turn has either acts or a `no_act_reason`, never both
- slot timestamps are real dates and times
- a status other than `ok` has a reason
- `secondary` differs from the primary

Turns that fail are relabelled once. The retry prompt says not to change the translation
to make the agents look consistent. Acts that still fail keep their raw labels and are
marked `untranslatable`. First-pass and final errors are logged in `meta.validation`.

## Known, accepted losses

- Attendee lists aren't recorded, so disagreements about who is in a meeting show only
  through the performatives (e.g. a `refuse` of `update_event`).
- Who performs an action isn't recorded. A request implies the receiver; an inform or
  agree implies the sender.
- What an act replies to isn't recorded. It can mostly be rebuilt from sender, receiver,
  meeting and slots.

## Note on FIPA conformance

A FIPA ACL message has exactly one performative. `performative` alone is that FIPA
performative. `secondary` is an annotation added on top, so that indirect speech acts
are recorded instead of being forced into one label.
