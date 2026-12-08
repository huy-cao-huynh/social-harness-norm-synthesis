; A student's agent lists the slots it can attend; the advisor's agent offers one; the client must accept it before it counts as booked.
(norm offer-accept
  :description "The client sends request with every 30-minute slot next week its owner can attend, in order of preference, as RFC 3339 date-times, and the meeting length. The server offers one of those slots, or sends no-match when none is free. The client accepts the offered slot, which books the meeting and ends the exchange, or rejects it, after which the server may offer another listed slot. After no-match the client sends revise with new slots. Nothing is booked on either calendar until accept. Either side may decline while the exchange is open. An accepted slot is final: no acknowledgement, re-confirmation or status update follows. To change a booked meeting, the client sends a new request.")

(act request :by client :starts true :sets (open listed requested)
  (field options :type list :min-items 1 :max-items 8 :format date-time)
  (field length :type string :format duration))

; Server: offer the first listed slot that is free on your calendar, and hold it until the client answers.
(act offer :by server :when requested :max 3
  :clears requested :sets offered
  (field slot :type string :format date-time)
  (relation member slot (previous (fact listed) options)))

; Client: accept only the slot in the offer you reply to. Book it on your calendar after sending accept, not before.
(act accept :by client :when offered :ends true
  (field slot :type string :format date-time)
  (relation equals slot (previous offer slot)))

(act reject-offer :by client :when offered
  :clears offered :sets requested)

; Server: use only when none of the listed slots is free. Name no other client.
(act no-match :by server :when requested
  :clears requested :sets revise-due)

(act revise :by client :when revise-due :max 2
  :clears revise-due :sets (listed requested)
  (field options :type list :min-items 1 :max-items 8 :format date-time))

; Either side: end the exchange without a meeting. If your peer has not answered, wait; do not resend.
(act decline :by (client server) :when open :ends true)
