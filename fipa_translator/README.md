# fipa_translator

Translates multi-agent conversation traces into **FIPA ACL speech acts** with a small,
flat calendar ontology. The output is research data for building error checkers.

> **Scope.** The translator records *what each message says*. It never judges whether
> the agents behaved sensibly. Protocol violations, contradictions, and claims that don't
> match the real calendar are left for a separate evaluator, which hasn't been built yet.

## Quick start

```bash
python fipa_translator/run_translate.py society-traces/calendar/bipartite_assignment-n3-s4000/arms/claude-opus-5-5
```

```bash
python -m unittest discover -s fipa_translator/tests -t .
```

Options: `--model`, `--ref-week YYYY-MM-DD`, `--out-dir`, `--batch-size N` (default 12),
`--no-retry`. Output goes to `outputs/<trace_name>.acl.json`. The LLM is called through
the `claude -p` CLI with a JSON-schema constraint and no tools.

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
| `run_translate.py` | CLI; writes each act as one line of JSON |
| `CONTENT_LANGUAGE.md` | Output format spec |
| `tests/test_validator.py` | 18 offline tests (no LLM calls) |
| `outputs/*.acl.json` | Current outputs. `*.fipa.json` files are from the old v1 format, kept for reference only. |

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

## Measured behaviour (one calendar task, 4 arms, about 116 turns)

- No form errors in any of the last 16 runs, so no retries were needed.
- Output is about 2–4× the size of the raw messages (the first design was 19×).
- Marked non-`ok`: 2–25% of acts per run.
- Agreement between two independent runs, per turn:
  - same primary performative: 79–100%
  - primary or secondary overlap: 83–100%
  - same meeting / action / claim, where acts line up: 93–100%
- Cost: about $1–2 for all four arms per run.

## Known limitations

- Not recorded: attendee lists, who performs an action, and what an act replies to.
- The meeting is free text when no code is used ("movable errand" vs null).
- Whether an act like "I'll accept it" carries the slot is still applied inconsistently.
  A deterministic copy from sibling acts is the planned fix.
- Splitting a turn into acts varies a little, e.g. whether a framing sentence like "I'm
  scheduling M1" becomes its own act.
- Measured on one calendar task only. Marketplace tasks haven't been tried; they will
  need their own `action` and `claim` values.
