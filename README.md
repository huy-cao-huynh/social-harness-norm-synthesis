# social-harness-norm-synthesis

This pipeline generates agent norms and protocols for any task type given behavioral traces. It instructs an agent to analyze traces, produce 3 candidate norm documents in the Social Harness norm language, and refines them
them through live re-runs and repair.

## Pipeline

1. **Analyze traces.** 
  A Claude agent analyzes a set of traces by measuring task efficiency and effectiveness. While task outcome and efficiency may be related, the agent judges them separately. Positive outcomes may have poor task efficiency and negative outcomes may have excellent task efficiency.
2. **Generate norms.** 
  The agent writes 3 candidate norm documents (during training, it also logs every constraint the language can't express yet) focused on maximizing task efficiency and the limitations found in part 1.
3. **Run live tasks.** 
  Re-run a subset of tasks with each norm loaded in the daemon and enforced by its firewall. The subset covers pass/fail crossed with good/bad flow.
4. **Find gaps and iterate.** Find what each norm fixed or missed in the re-runs, edit it, and return to step 3.
   After round one, gap analysis uses re-run traces, not the originals.

## Outputs

Each pipeline run writes its candidates as `.lisp` files (one `norm` declaration, then one `act` per performative).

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
{"id": "LL-001", "language_commit": "d4c9141", "norm": "office-hours-booking", "run": "<E1-S1 run id>",
 "messages": [4, 9], "wanted": "The server must answer a proposal within 60 seconds.", "construct": "turn",
 "why_not": "Norms add no timers; :after only refuses an act sent too early.", "workaround": null,
 "proposal": "(act offer ... :within (requested 60))",
 "effect": "Conversations that stall after a proposal gets no reply.", "status": "open"}
```
