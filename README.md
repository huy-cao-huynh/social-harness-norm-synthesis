# social-harness-norm-synthesis

This pipeline generates agent norms and protocols for any client-server task type from behavioral traces. An agent analyzes the traces, writes candidate norm sets in the Social Harness norm language, compiles them with the harness compiler, and refines them through live re-runs and repair.

## Pipeline

1. **Analyze traces.**
  A Claude agent analyzes the conversations in a trace set for task efficiency, communication effectiveness and task effectiveness. It judges how the agents communicated, not how the task turned out: a conversation with a good outcome can still communicate poorly, and one with a bad outcome can communicate well. It reads conversations and any role context, and leaves grades and other outcome records unread, so the same analysis works on ungraded traces.
2. **Generate norms.**
  The agent writes candidate norm sets that target the communication problems found in step 1, as many as the analysis supports. A candidate is a folder of one or more norm documents that a server loads together; agents can start any norm in it, and each conversation runs one norm at a time. Every candidate is compiled with `tools/norm-check`, a pinned copy of the harness compiler. During training, the agent also logs every constraint the language can't express yet.
3. **Run live tasks.**
  Re-run a subset of tasks with each candidate loaded as the daemon's norms directory and enforced by its firewall. The subset covers pass/fail crossed with good/bad flow.
4. **Find gaps and iterate.** Find what each candidate fixed or missed in the re-runs, edit it, and return to step 3.
   After round one, gap analysis uses re-run traces, not the originals.

Steps 1 and 2 are the `norm-synthesis` skill in `.claude/skills/norm-synthesis/`.

## Running steps 1 and 2

### Setup (once per machine)

1. Install Node.js 18 or later.
2. Install the norm compiler's dependencies:
   ```sh
   npm --prefix tools/norm-check ci
   ```
3. Check the compiler on the harness's example norms. Every line should read `ok`:
   ```sh
   npm --prefix tools/norm-check run check -- .claude/skills/norm-synthesis/references/examples
   ```
4. Make sure the skill is at `.claude/skills/norm-synthesis/SKILL.md`; Claude Code only finds a skill whose `SKILL.md` sits directly in its folder.

The skill stops and asks you to finish setup if `tools/norm-check/node_modules/` is missing.

### Each run

1. Start Claude Code in this folder (`social-harness-norm-synthesis/`) so it loads the project skill.
2. Fill in the prompt below and paste it.

| Placeholder | What to put |
|---|---|
| `<trace-folder>` | The folder that holds the conversations, relative to this folder. It can also hold role context and outcome records; the skill sorts them and leaves outcome records unread. |
| `<run-id>` | A name for this pipeline run. The analysis goes to `outputs/<run-id>/` and the candidates to `experiments/<run-id>/`. |
| `<scope>` | Which part of the trace folder to analyze: everything, or a subfolder for a pilot. |
| `<exclusions>` | Folders or files the skill must leave unread, such as held-out traces or post-run summaries. Write `none` if there are none. |

For a new trace set, run a pilot on a small scope first and review `task-card.md` (especially "Inputs used") and a few `analysis.jsonl` lines before running the full set.

### Prompt

```text
Use the norm-synthesis skill. Trace folder: <trace-folder>. Run id: <run-id>.
Scope: <scope>. Also leave unread: <exclusions>.

When you finish, report: the number of conversations analyzed, the step 1c metrics,
each candidate and its norms with what they target, and the number of language-log entries.
```

**Example (E1-S1 training set):** trace folder `social-harness-paper/runs/`, run id `e1s1-r01`, scope `social-harness-paper/runs/E1-S1-N3-gpt-5-4/` for the pilot, then everything; exclusions `social-harness-paper/trace-review/` (LLM summaries written after each run).

## Outputs

Each pipeline run writes its analysis to `outputs/<run-id>/` and its candidates to
`experiments/<run-id>/`, where the harness runner loads them:

```
outputs/<run-id>/
  task-card.md          # task type, roles, objectives, conversation variables, inputs used
  analysis.jsonl        # one line per conversation: metrics, how it ended, problems
  candidates.md         # problem summary, then each candidate and its norms
  language-log.jsonl    # constraints the language can't express yet
experiments/<run-id>/
  <candidate>/          # one experiment per candidate
    norms/              # the norms directory a server would load
      <norm>.lisp
    runs/               # written later by the runner
```

Each norm document has one `norm` declaration, then one `act` per performative.

**Example**:
```lisp
(norm alternating-offers
  :description "The client opens with a topic and candidate meeting slots for the server. The recipient of an offer accepts one offered slot, or rejects the offer and proposes alternatives in one counter-propose message. Counteroffers alternate between the two. Only the recipient of the current offer may counteroffer or accept it. Acceptance by either completes the agreement; no further confirmation or acknowledgement is needed. Either may cancel a pending negotiation or the agreed meeting without giving a reason. After cancellation, the client may open a new request-propose.")

(act request-propose :by client :starts true :sets offered
  (field topic :type string :min-length 1
    :description "The meeting subject. Its duration and a broad timeframe such as next week are allowed; candidate times belong in options.")
  (field options :type list :min-items 1 :max-items 3 :format date-time)
  (field length :type string :format duration))

(act counter-propose :by (recipient (fact offered))
  :when offered :sets offered
  (field options :type list :min-items 1 :max-items 3 :format date-time)
  (field length :type string :format duration))

(act accept-proposal :by (recipient (fact offered))
  :when offered :clears offered :sets agreed
  (field slot :type string :format date-time)
  (relation member slot (previous (fact offered) options)))

(act cancel :by (client server) :ends true)
```

It also writes a `language-log.jsonl`, one JSON object per constraint the agent wanted but couldn't write.

**Example:**
```json
{"id": "LL-001", "language_commit": "d4c9141", "candidate": "<candidate name>", "norm": "office-hours-booking", "run": "<E1-S1 run id>",
 "conversation": "<conversation id>", "messages": [4, 9],
 "wanted": "The server must answer a proposal within 60 seconds.", "construct": "turn",
 "why_not": "Norms add no timers; :after only refuses an act sent too early.",
 "proposal": "(act offer ... :within (requested 60))",
 "effect": "Conversations that stall after a proposal gets no reply.", "status": "open"}
```
