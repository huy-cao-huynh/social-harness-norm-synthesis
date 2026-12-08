; A tau2 customer (client) and a service agent (server) send plain text in acts.
; Nothing but the act shape is enforced: either side may send at any time, and
; only the customer ends. This separates the cost of writing acts from the
; cost of any rule.
(norm tau-open
  :description "The customer opens with what they need. After that, the customer and the agent may each send a message at any time. Only the customer ends the conversation, with an end act whose signal is one of ###STOP###, ###TRANSFER### or ###OUT-OF-SCOPE###.")

(act open :by client :starts true :sets talking
  (field text :type string :min-length 1))

(act say :by (client server) :when talking
  (field text :type string :min-length 1))

(act end :by client :when talking :ends true
  (field text :type string :optional true)
  (field signal :type string :min-length 1))
