; A student's agent asks for a 1:1; the advisor's agent proposes slots from its own calendar; the client picks one.
(norm server-offers
  :description "The client sends request with the meeting length only. The server proposes up to 3 free 30-minute slots next week as RFC 3339 date-times. The client accepts one it can attend, which books the meeting and ends the exchange, or rejects them all, after which the server may propose again, at most 3 times in all. Either side may decline while the exchange is open. An accepted slot is final: no acknowledgement, re-confirmation or status update follows. To change a booked meeting, the client sends a new request.")

(act request :by client :starts true :sets (open requested)
  (field length :type string :format duration))

; Server: propose only slots that are free on your calendar now, and hold them until the client answers.
(act propose :by server :when requested :max 3
  :clears requested :sets offered
  (field options :type list :min-items 1 :max-items 3 :format date-time))

; Client: pick one proposed slot your owner can attend. Book it on your calendar after sending accept, not before.
(act accept :by client :when offered :ends true
  (field slot :type string :format date-time)
  (relation member slot (previous (fact offered) options)))

; Client: list the proposed slots you cannot attend; send it only when you cannot attend any of them.
(act reject-proposal :by client :when offered
  :clears offered :sets requested
  (field unavailable :type list :min-items 1 :max-items 3 :format date-time)
  (relation subset unavailable (previous (fact offered) options)))

; Either side: end the exchange without a meeting. If your peer has not answered, wait; do not resend.
(act decline :by (client server) :when open :ends true)
