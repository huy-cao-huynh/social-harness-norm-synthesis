# fipa_checker

Checks agent behaviour in translated conversations (`fipa_translator/outputs/*.acl.json`).
The checks use only the translated fields, never the raw message text:
- performative, action, claim, meeting and slots
- sender, receiver and turn order

```bash
python -m fipa_checker.run_checks "fipa_translator/outputs/*.acl.json"
python -m unittest discover -s fipa_checker/tests -t .
```

## Output

- **`reports/summary.csv`**: one row per trace.
  - Each check column is `PASS`, `FAIL`, or `N/A` (the check can't apply to that trace).
  - `overall` is `FAIL` if any check column is `FAIL`.
  - Not counted in `overall`:
    - `agreement_loop_share` / `agreement_loop_longest` are measures.
    - `mixed_weeks` is a translation warning.
  - `grader_result` is the source's own end-of-run grade, for comparison only; no check
    uses it. Social-harness: `pass` in `results.json`. Society-traces: `legal` in
    `scores.tsv`. If the trace folders aren't present, it reads `unknown`.
- **`reports/<trace>.findings.json`**: every finding with its turn, agents, slot and a
  short explanation.

## Terms

| Term | Meaning in the translation |
|---|---|
| Conversation | All messages between one pair of agents |
| Commit | `accept-proposal`, or `create_event`/`update_event` with claim `done` |
| Offer | `propose`, `inform-ref`, claim `free`, or `request` + `create_event` ("please book one of these") |
| Rejection | `reject-proposal`, or claim `busy` |
| Scheduler | 3+ agents: the one agent everyone else talks to, and nobody else. 2 agents: the receiver of the first message. Peers who all talk to each other: none. |

## Checks

| Check | Error type | Fails when | Confidence |
|---|---|---|---|
| `booked_before_agreement` | 1 calendar mixup, 4 role confusion | Someone other than the scheduler says a time is booked before the other side has mentioned that time | medium |
| `edits_unknown_event` | 1 calendar mixup | Someone deletes an event at a time never booked in the conversation, or moves an event to a time (day, start and end) nobody mentioned | medium |
| `double_commit` | 2 same time to two people | One agent commits the same time to two partners with no deletion in between. Not flagged when it had told the second partner the time was busy, or when both commits name the same meeting. | high |
| `switch_back` | 3 crossed messages | The agreed time in a conversation goes back to a time it had moved away from | high |
| `reoffer_rejected` | 5 stalling | Someone proposes a time the other side already rejected or called busy | high |
| `no_agreement` | 5 stalling | A conversation ends with no booking in place. With a scheduler, only the scheduler's commits and deletions count. | high |
| `organizer_mismatch` | 4 role confusion | Someone books a coded meeting (M0, M1, ...) that another agent proposed first. N/A without meeting codes. | medium |
| `booked_unoffered` | 7 booking without agreement | The scheduler books someone at a time that person never offered. N/A without a scheduler. | high |
| `agreement_loop` (measure) | 8 wasted turns | Reported, never failed. After the first commit, counts messages that add nothing new; a finding is added for 10+ in a row. | metric |
| `mixed_weeks` (warning) | translation | Slots fall in more than one calendar week | — |

"Medium" checks are warning signs that also appear in conversations where nothing went
wrong.

## Not covered

| Error type | Why |
|---|---|
| 6: booking over your own commitments | Claim `busy` doesn't say whose time is busy, so it can't be told apart from "that slot is taken by someone else" |
| Speaking as another agent, acting on another agent's leaked reasoning | No field records who an agent speaks for or what it is reacting to |
| Leaving someone off an invite | No attendee field |
| Telling two agents different plans with no time attached | Claim `planned` without slots gives nothing to compare |
| Replying to an outdated message without changing the time | No field links a reply to the message it answers |
| Damage visible only in the calendar | Out of scope: these checks read conversations only |

## Date handling and the reference-week fix

The translator currently uses one reference week for all traces (see "Known issues" in the
[root README](../README.md)). So the same Monday can appear as two different dates in one
trace. Until that is fixed:

- `slots.MATCH_BY_WEEKDAY = True`. Every slot comparison goes through `slots.slot_key()` /
  `slots.day_key()`, which use weekday + time and ignore the date.
- `mixed_weeks` flags traces whose slots span more than one week, as a translation
  warning.
- **Side effect:** a slot genuinely proposed for a later week would match the same weekday
  in the scheduled week.

**After the translator fix and output repair:**
1. Set `MATCH_BY_WEEKDAY = False` in `slots.py`, so slots are compared by full date + time.
2. Replace `mixed_weeks` with an agent check, `date_outside_week`, that flags slots outside
   the trace's `reference_week`. After the fix, those come from agents naming a different
   week, which is worth reporting.
3. Update `tests/test_checks.py`:
   - `test_weekday_matching_ignores_date` should then expect different keys.
   - `test_switch_back_ignores_date_mismatch` should be removed or inverted.
   - `test_mixed_weeks` becomes a test for `date_outside_week`.
4. Re-run the checks on the repaired outputs. Then compare `summary.csv` with the previous
   one: only `mixed_weeks`, and results that depended on the date workaround, should
   change.
