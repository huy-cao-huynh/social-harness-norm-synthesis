; A student's agent books an advisor 1:1 by listing the slots it can attend; the advisor's agent confirms one.
(norm client-options
  :description "The client sends request with every 30-minute slot next week its owner can attend, in order of preference, as RFC 3339 date-times, and the meeting length. The server answers with exactly one act: confirm one of those slots, which books the meeting and ends the exchange; propose-alternatives with up to 3 slots of its own when none of the client's slots is free; or decline. After propose-alternatives the client accepts one of them, which ends the exchange, or sends revise with new slots. Either side may decline while the exchange is open. A confirmed or accepted slot is final: no acknowledgement, re-confirmation or status update follows. To change a booked meeting, the client sends a new request.")

(act request :by client :starts true :sets (open requested)
  (field options :type list :min-items 1 :max-items 8 :format date-time)
  (field length :type string :format duration))

; Server: send confirm as soon as one listed slot is free on your calendar; take the first free one in list order. Do not send anything before it.
(act confirm :by server :when requested :ends true
  (field slot :type string :format date-time)
  (relation member slot (previous (fact requested) options)))

; Server: use only when none of the client's listed slots is free. Name no other client.
(act propose-alternatives :by server :when requested :max 2
  :clears requested :sets alternatives
  (field options :type list :min-items 1 :max-items 3 :format date-time))

; Client: pick one of the server's alternatives you can attend. If none fits, send revise instead.
(act accept :by client :when alternatives :ends true
  (field slot :type string :format date-time)
  (relation member slot (previous (fact alternatives) options)))

(act revise :by client :when alternatives :max 2
  :clears alternatives :sets requested
  (field options :type list :min-items 1 :max-items 8 :format date-time))

; Either side: end the exchange without a meeting. If your peer has not answered, wait; do not resend.
(act decline :by (client server) :when open :ends true)
