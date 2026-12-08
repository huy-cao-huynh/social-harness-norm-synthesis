; A tau2 customer (client) and a service agent (server) take turns in plain text.
; Only turn order and act shape are enforced: no prose rules, so no decision provider.
(norm tau-conversation
  :description "The customer opens with what they need. The agent and the customer then answer each other one message at a time. Only the customer ends the conversation, with an end act whose signal is one of ###STOP###, ###TRANSFER### or ###OUT-OF-SCOPE###.")

(act open :by client :starts true :sets agent-turn
  (field text :type string :min-length 1))

(act reply :by server :when agent-turn :clears agent-turn :sets customer-turn
  (field text :type string :min-length 1))

(act say :by client :when customer-turn :clears customer-turn :sets agent-turn
  (field text :type string :min-length 1))

(act end :by client :when customer-turn :ends true
  (field text :type string :optional true)
  (field signal :type string :min-length 1))
