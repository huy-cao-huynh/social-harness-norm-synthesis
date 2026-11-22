# fipa_translator

Translates multi-agent conversation traces into **FIPA ACL speech acts** with a small,
flat calendar ontology. The output is research data for checking agent behaviour (planned: a state machine
over valid and invalid act sequences).

> **Scope.** The translator records *what each message says*. It never judges whether
> the agents behaved sensibly. Protocol violations, contradictions, and claims that don't
> match the real calendar are left to a separate evaluator.

## Quick start

```bash
python fipa_translator/run_translate.py society-traces/calendar/bipartite_assignment-n3-s4000/arms/claude-opus-5-5
```

```bash
python -m unittest discover -s fipa_translator/tests -t .
```

Options: `--model` (default `claude-sonnet-5-5`), `--effort` (default `medium`), `--ref-week YYYY-MM-DD`
(overrides the automatic reference week, see below), `--out-dir`, `--batch-size N` (default 12), `--no-retry`.
Output goes to `outputs/<trace_name>.acl.json`. The LLM is called through the `claude -p` CLI with a
JSON-schema constraint, no tools, no MCP servers, a short custom system prompt, and an empty working
directory (so no CLAUDE.md or memory is loaded). Each call sees the conversation only up to the end of its
batch, rendered compactly as `[id] sender -> receiver: text`; token usage per call is logged in `meta.calls`.

## Pipeline

```
trace files ──► parser.py ──► turns ──► translator.py ─────────────────────► .acl.json
(moltzap logs,  deterministic  {turn_id, │  1. label batches via claude -p   (turns + acts
 transcript)    merge/dedupe   sender,   │  2. validate FORM (validator.py)   + meta log)
                               receiver, │  3. retry failing turns once
                               raw_text} │  4. still failing → untranslatable
                                         │  5. deterministic tz fill (logged)
                                         └─ vocabulary from ontology.py, schema from schema.py
```

1. **Parse (deterministic).** `parser.py` turns raw logs into a flat, time-ordered list
   of turns. It supports:
   - society-traces arm directories: every agent's `moltzap-history.ndjson` merged and
     deduped by `postId`
   - a single agent's moltzap log
   - social-harness `transcript.json`
   - both the current and the legacy (moltzap-bench) log formats

   Sender and receiver come from here, never from the LLM.
2. **Label (LLM).** `translator.py` sends turns in batches of 12. Every call sees the
   **whole trace** as context, so references like "that slot" or "the invite" can be
   resolved. It labels only its own batch, and the acts already labelled are listed for
   consistency. The output must match `schema.SCHEMA`.
3. **Validate form (deterministic).** `validator.py` checks only that the translation is
   well-formed (see below).
4. **Retry once.** Turns with form errors are relabelled once, with the exact errors
   included and the instruction *"do not change the translation to make the agents look
   consistent."* Acts that still fail keep their raw labels and are marked
   `untranslatable`.
5. **Normalize (deterministic, logged).** One documented format rule: if a turn's slots
   carry exactly one distinct timezone, slots with no zone get it. Every fill is logged in
   `meta.normalization`.

## Files

| File | Role |
|---|---|
| `ontology.py` | The vocabulary, defined in one place: 22 performatives with definitions, 5 actions, 4 claims, 3 statuses. The prompt and schema are built from it. |
| `schema.py` | JSON schema that constrains the LLM's output |
| `translator.py` | Prompt, batching, `claude -p` call, retry, normalization, output assembly, stats |
| `validator.py` | Form-only checks; `format_slot` |
| `parser.py` | Deterministic parsing of trace logs |
| `run_translate.py` | CLI; picks the reference week per trace; writes each act as one line of JSON |
| `CONTENT_LANGUAGE.md` | Output format spec |
| `tests/` | Offline tests (no LLM calls): validator, output, prompt, reference week |
| `outputs/*.acl.json` | Current outputs (old v1 `*.fipa.json` outputs were removed; they remain in git history) |

## Output, per act

```json
{"id": "T6.2", "performative": "inform", "secondary": null, "meeting": "M1",
 "slots": ["2026-08-10T14:00/15:00 PT"], "action": null, "claim": "free", "status": "ok"}
```

| Field | Meaning |
|---|---|
| `performative` | Primary FIPA performative (one of 22): what the speaker wants the receiver to do or respond to |
| `secondary` | Optional second performative for the same content: the literal form of an indirect speech act ("Would Mon work?" = propose / query-if), or the competing reading when `ambiguous` |
| `meeting` | The meeting code as used ("M1"); otherwise the title as stated; otherwise null |
| `slots` | Ordered (preferred first). Dates resolved against the reference week; timezone as written |
| `action` | `create_event`, `update_event`, `delete_event`, `accept_invite`, `decline_invite`, or null |
| `claim` | For inform-type acts: `done`, `planned`, `free`, `busy`, or null |
| `status` | `ok`, `ambiguous` or `untranslatable`; `reason` is present when not `ok` |

Turns with no communicative content get `acts: []` and a `no_act_reason`. The turn's
`raw_text` is the evidence for its acts. `meta` holds stats, first-pass and final
validation errors, normalization fills, and per-call cost.

## What the validator checks, and what it deliberately doesn't

| Checked (translation form) | Not checked (agent behaviour, left to the evaluator) |
|---|---|
| Every input turn labelled exactly once | Reply order and FIPA protocol conformance |
| A turn has either acts or a `no_act_reason`, never both | Accepting a proposal nobody made |
| Slot timestamps are real dates and times | Backwards or implausible slots |
| A non-`ok` status has a reason | Whether a claim is true |
| `secondary` differs from the primary | Vague or missing details in what agents said |

## Reference week

Bare weekdays and "next week" are dated against a reference week, chosen per trace by
`run_translate.infer_reference_week` and recorded as `reference_week` and
`reference_week_source`:

| Trace | Week | `reference_week_source` |
|---|---|---|
| society-traces | `weekStart` from the arm's `input.json` (`spec.grader.inputs.slotMap`) | `input.json:slotMap.weekStart` |
| social-harness | The first Monday after the first message (personas say "next week") | `first-message+next-monday` |
| Either, with `--ref-week` | The given Monday | `--ref-week` |
| Neither found | `REFERENCE_WEEK` (2026-08-10) | `default` |

**Earlier outputs.** Before this rule, every trace used 2026-08-10. Social-harness runs
(2026-09-03/04) mean 2026-09-07, so their bare weekdays had been dated four weeks early
while dates written by agents were kept, and some traces mixed two weeks.
The existing outputs were repaired once without calling the LLM. Slots dated Aug 10–14
moved to the same weekday of Sep 7–11, after confirming that no message
names an August date and that no slot lies outside those two weeks. Each repaired output
logs what moved in `meta.normalization.reference_week_repair`. Only slot dates changed;
performatives, actions, claims and meetings are untouched.
