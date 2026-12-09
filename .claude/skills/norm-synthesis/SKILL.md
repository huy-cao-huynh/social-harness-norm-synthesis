---
name: norm-synthesis
description: Analyzes recorded client-server agent conversations on one task type and writes candidate Social Harness norm sets (folders of .lisp norm documents), compiled with the harness compiler, plus a language change log. Use when synthesizing norms or protocols from agent traces, graded or ungraded.
argument-hint: "[trace-folder] [run-id]"
---

# Norm synthesis

Turn a folder of agent conversations on one task type into candidate norm sets that a Social Harness
server could publish for that task. This skill covers two steps: **analyze conversations**, then
**generate norms**.

Arguments: `$ARGUMENTS` names the trace folder and a run id. Ask for whichever is missing.

## Overview

A norm is a published contract for one kind of exchange between a client and the server agent. Its goal
is to make each conversation reach an explicit outcome in fewer messages and with less ambiguity. It does
this by setting which acts each side may send, in what order, and what each act must carry. The firewall
refuses any message that breaks the norms, so well-designed norms make the efficient path the only one
available.

A **candidate** is a set of one or more norms that a server loads together from its norms directory.
Three facts about the harness shape every candidate:

- Every norm in the set is available to every agent, and the agent that starts an exchange chooses the
  norm by naming it in the starting act.
- A conversation runs one norm at a time: once an exchange starts, only that norm's acts pass until one
  of them ends it. Nothing carries over from one exchange to the next.
- Every message must be an act of some loaded norm. What the set has no act for, agents cannot say.

This skill judges communication, not outcomes. A conversation that reached a good result can still be slow
or confused, and one that failed can still be well run, with the failure caused by tools or outside state.
Analyze how the agents talked: how efficiently, how clearly, and whether the exchange reached an explicit
end. Then design candidates that fix what lies within a norm's reach, and log what the language cannot yet
express.

## Before you start

1. Confirm the compiler is installed: `tools/norm-check/node_modules/` exists. If it does not, stop and ask
   the user to run the setup in the repository's `README.md` before you continue.
2. Read `references/norms.md` in full: the norm language, the well-formedness rules, and how each message
   is checked.
3. Read the "Vocabulary" and "Message firewall" sections of `references/spec.md`: what the harness records
   and what a check can see.
4. Skim `references/examples/*.lisp` for patterns of turn rules. They all schedule meetings; base every act
   you write on this task's conversations.

Name each side by its harness role (server agent, client) and by the role its conversations give it, such
as "the client, a student".

## Checklist

Copy this into your working notes and tick items off:

```
- [ ] 0. Confirm the compiler is installed; read the references
- [ ] 1a. Survey the trace folder and write the task card
- [ ] 1b. Analyze every conversation into analysis.jsonl
- [ ] 1c. Summarize the problems and metrics
- [ ] 2a. Decide the candidates and the norms in each
- [ ] 2b. Write the norm documents
- [ ] 2c. Compile every candidate until it passes; review the design
- [ ] 2d. Write candidates.md and language-log.jsonl
- [ ] 3. Final check
```

## Step 1: Analyze conversations

### 1a. Survey the folder and write the task card

Explore the trace folder and sort what you find into three groups:

- **Conversations** (required). The messages between one client and the server agent, in order, with each
  message's sender and text, and its reply reference when recorded. Social Harness stores exactly this
  (spec.md, "Reading conversations"); other harnesses' transcripts carry the same information under other
  field names. When one transcript holds several conversations, group its messages by client-server pair.
- **Role context** (use when present). What each agent was given before the run, such as personas,
  instructions or messages from its principal. Use it to learn each side's objectives and what it knows at
  the start.
- **Outcome records** (leave unread). Anything that records how a run turned out or the state after it:
  grades, verdicts, answer keys, final calendars or databases, and summaries written after the run. Set
  these aside even when they are present, so the analysis works the same on ungraded traces. Firewall
  decision records are not outcome records: they describe messages, so use them to count refusals.

Then write `task-card.md`:

- **Task type.** One sentence on what the exchange is for.
- **Roles.** Which agent is the server agent, which are clients, how many clients per run, and whose
  interests each side represents.
- **Objectives.** What each side aims to achieve for its principal, and what it puts first (for example,
  settling quickly versus getting a preferred value). Note where the two sides' priorities differ: a
  norm's turn rules decide whose priorities shape the exchange.
- **Conversation variables.** Each value the exchange must settle or pass along (a time, an amount, an
  identifier, a choice), its type and shape, and who knows it when: at the start, or only after a message
  states it. Without role context, take a value as known to its sender from the first message that states
  it.
- **Inputs used.** Every file or file pattern you read, its group, and why. List the outcome records you
  set aside.

### 1b. Analyze each conversation

For every conversation, append one line to `analysis.jsonl` as you finish it:

```json
{"run": "<run id>", "conversation": "<conversation id>",
 "metrics": {"messages": 14, "messages_to_agreement": 6, "redundant_messages": 5, "refused_messages": null},
 "ended": "agreed",
 "flow": "bad",
 "problems": [
   {"messages": [4, 9], "type": "unanswered-message",
    "what": "The client proposed three times; the server never answered the third proposal.",
    "norm_addressable": "partly",
    "why": "A norm can make answer or cancel the only acts while a proposal is open, but cannot make a reply arrive."}
 ]}
```

- **`messages`** in a problem are positions within the conversation, counted from 0, so another agent can
  find them.
- **`metrics`**: `messages` is the conversation's total. `messages_to_agreement` counts up to and including
  the message that settled the exchange, or is null if none did. `redundant_messages` counts messages that
  add no new information or commitment: repeats, re-confirmations, restatements. `refused_messages` comes
  from firewall records when the folder has them, and is null otherwise.
- **`ended`**: `agreed` when both sides explicitly committed to the same values, `declined` when one side
  explicitly closed without agreement, `unresolved` when the conversation stopped with no explicit close.
- **`flow`**: `good` or `bad`, your judgment of how well the agents communicated, independent of how the
  task turned out.
- Judge from what the messages show. A message saying something was done is a claim; record it as one.

**Problem types.** Pick a type from this starting list. When none fits, write `other:<short-label>`, define
it in `what`, and reuse the same label for the same problem in later conversations.

| Dimension | Type | Meaning |
|---|---|---|
| Efficiency | `redundant-message` | Repeats, re-confirms or restates something already settled. |
| | `stall` | Several messages pass with no new information or commitment. |
| | `unanswered-message` | A proposal or question gets no response. |
| | `avoidable-round-trip` | Information that fit in one message took several. |
| Communication | `ambiguous-reference` | A message refers to something the recipient cannot identify uniquely. |
| | `missing-information` | A message lacks something the recipient needs to act on it. |
| | `contradiction` | A message conflicts with an earlier message from either side. |
| | `ignored-content` | A reply disregards part of the message it answers. |
| Task effectiveness | `unresolved-end` | The conversation stops with no explicit agreement or close. |
| | `premature-close` | One side closes before the exchange settled what it needed. |
| | `unilateral-commitment` | One side treats as agreed something the other side did not accept. |

**`norm_addressable`** is `yes`, `partly` or `no`, with the reason in `why`. Base it on what the references
say a norm checks: one conversation's messages, at the moment each is sent. Problems that stem from other
conversations, tools or private state are usually `no`; say which in `why`.

For large trace sets, give batches of runs to subagents along with the task card and this schema, then
spot-check their lines against the transcripts before keeping them.

### 1c. Summarize

Open `candidates.md` with the summary the candidates answer to:

- Each problem type with its count, split by `norm_addressable`, and 2-3 example conversations. Promote any
  `other:` label that recurs across conversations to a named type here.
- Aggregate metrics: median messages per conversation, median messages to agreement, the share of
  conversations by `ended`, and total redundant messages.

## Step 2: Generate norms

### 2a. Decide the candidates and the norms in each

Write as many candidates as the analysis supports. Each candidate is a different answer to the problems in
1c, such as which side proposes values, how permissive the turn rules are, which content checks to
include, or how the exchange is divided into norms. Each costs a full set of re-runs in step 3, so state
in one line per candidate what it targets or tries that the others do not. Favor one side when the task
calls for it, and say why.

Within a candidate, decide how many norms it needs:

- **Keep steps that share values in one norm.** Relations and facts work only within one exchange, so a
  step that must check or repeat an earlier step's value belongs in the same norm as that step.
- **Split exchanges that stand alone.** An exchange that can start fresh, without values from another,
  can be its own norm, which agents start when they need it.

State in one line per norm what exchange it governs and, when the candidate has several, why it is
separate from the others.

### 2b. Write each norm document

Write each candidate as an experiment the harness runner can load, `experiments/<run-id>/<candidate-name>/norms/`,
holding one `<norm-name>.lisp` per norm:
one `norm` declaration, then one `act` per performative. Ground each choice in norms.md:

- **Describe the exchange in the norm's `:description`.** `read_norms` gives every agent each norm's
  description and full document, so this is how agents learn the intended flow and which norm to start.
  A norm description creates no text rule.
- **Decide what the set covers.** Since every message must be an act, choose which exchanges and messages
  from the traces the set gives acts for, and which it leaves out on purpose. Each conversation in the
  traces that ended `agreed` should still be expressible under the candidate.
- **Fit fields to the task card.** Give each act the fields its sender knows at that turn and its
  recipient needs to act.
- **Order acts with facts.** Use `:when`, `:sets` and `:clears` so each act is available exactly when it
  makes sense, and `:max` to cap repeats such as re-confirmations.
- **Decide how each exchange ends.** Choose which acts end the norm and who may send them, keeping in
  mind that a conversation cannot start another norm until the current one ends.
- **Tie values together with relations.** When a field must repeat or choose from an earlier act's value,
  use `equals`, `member` or `subset`. A relation follows the reply chain, so the act replies to the message
  that carries the source value.
- **Check content exactly.** Express field constraints with types, formats and bounds. A field
  `:description` creates a text rule judged by an LLM decision provider and requires the server to
  configure one, so use it only when no exact check fits, and justify it in `candidates.md`.
- **Comment acts that agents could confuse.** Add a one-line `;` comment beside such an act: when to choose
  it, and what to send if the expected reply never comes, using only what that agent can see. Comments
  reach agents through `read_norms`.

### 2c. Compile and review

Compile every candidate with the harness compiler, from the repository root:

```
npm --prefix tools/norm-check run check -- experiments/<run-id>
```

It compiles each document, then each candidate as the set a server would load, and prints the first rule
each failing document breaks. Fix the document and re-run until every candidate passes. Record
`compiled: yes` and the commit from `tools/norm-check/SOURCE.md` for each candidate in `candidates.md`,
along with whether the set needs a decision provider (the compiler reports it). If the compiler cannot
run, stop and tell the user what failed.

Then review each candidate's design, which the compiler does not judge: whether each field is something
its sender knows at that turn, whether the acts still allow every agreed exchange in the traces, and
whether each norm targets the problems 2a says it does.

### 2d. Write the outputs

Write `candidates.md` as described below. Log every constraint you wanted but the language cannot express
to `language-log.jsonl`, one line each. Each entry describes what the language cannot express and what new
syntax would allow it. A constraint that would need one norm's exchange to refer to another's belongs
under construct `scope`. Copy `language_commit` from `references/SOURCE.md`.

## Outputs

Write the analysis to `outputs/<run-id>/` and the candidates to `experiments/<run-id>/`:

| File | Contents |
|---|---|
| `outputs/<run-id>/task-card.md` | Step 1a, including the inputs used |
| `outputs/<run-id>/analysis.jsonl` | One line per conversation (step 1b) |
| `experiments/<run-id>/<candidate>/norms/*.lisp` | One experiment folder per candidate, one document per norm. The runner loads it as is and writes its runs beside `norms/`. |
| `outputs/<run-id>/candidates.md` | Problem summary and metrics (1c); then for each candidate: what it targets or tries that the others do not, which problems it addresses, which it leaves and why, what it leaves out of coverage and why, content checks included and why, any field descriptions and why, any side favored and why, `compiled`, commit, whether it needs a decision provider; then for each of its norms: the exchange it governs and why it is a separate norm |
| `outputs/<run-id>/language-log.jsonl` | One line per inexpressible constraint |

`language-log.jsonl` line:

```json
{"id": "LL-001", "language_commit": "d4c9141", "candidate": "<candidate name>", "norm": "<norm name>",
 "run": "<run id>", "conversation": "<conversation id>", "messages": [4, 9],
 "wanted": "<the constraint, in plain words>", "construct": "turn",
 "why_not": "<why current syntax cannot express it, naming the construct>",
 "proposal": "<sketch of new syntax, or null>",
 "effect": "<which step-1 problem it would fix>", "status": "open"}
```

`construct` is one of `sender`, `turn`, `fact`, `field`, `relation`, `scope`, `other`. `status` is one of
`open`, `accepted`, `rejected`.

## Final check

- Every conversation in the trace folder has exactly one line in `analysis.jsonl`.
- `task-card.md` lists every input used, and all of them are conversations, role context or firewall
  records.
- The compiler passes every candidate, run on the final files.
- Each candidate targets at least one `yes` or `partly` problem, and every addressable problem type is
  either targeted by some candidate or explained in `candidates.md`.
- Every `language-log.jsonl` entry names a construct and the step-1 problem it would fix.
