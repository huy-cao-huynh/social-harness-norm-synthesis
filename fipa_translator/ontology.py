"""Single source of truth for the translation vocabulary.

Design principle: the translator records WHAT WAS SAID, flatly. The performative carries
the main signal; four small content fields say what the act is about. Checking whether
agents behaved sensibly is the evaluator's job, never the translator's.

Per act:
  performative  one of the 22 FIPA ACL performatives
  meeting       code the speaker uses ("M1"), else the title as stated, else null
  slots         ordered time slots discussed (preferred first)
  action        calendar tool action discussed, or null
  claim         what an inform-type act asserts: done | planned | free | busy | null
"""
from __future__ import annotations

from typing import Dict

LANGUAGE = "calendar-flat-v2"
ONTOLOGY = "calendar-v2"

# FIPA ACL Communicative Act Library (SC00037J): all 22 performatives.
PERFORMATIVES: Dict[str, str] = {
    "accept-proposal": "Accept a proposal (e.g. a proposed slot) made earlier by another agent.",
    "agree": "Commit to perform an action the OTHER agent requested or asked about.",
    "cancel": "Withdraw the speaker's OWN earlier request. Not 'cancel a meeting' "
              "(that is request/inform with action delete_event).",
    "cfp": "Call for proposals: ask the receiver to propose times/terms for a meeting.",
    "confirm": "Assert something the receiver asked about or was unsure of.",
    "disconfirm": "Assert that something the receiver believes or asked about is false.",
    "failure": "Report that the speaker attempted an action and it failed.",
    "inform": "Assert a fact: availability, status, a completed action, or the speaker's own plan.",
    "inform-if": "Inform whether a proposition is true (macro act; rare, prefer inform/confirm).",
    "inform-ref": "Answer a query-ref with the object(s) asked for (e.g. listing free slots).",
    "not-understood": "Say an earlier message could not be understood.",
    "propagate": "Ask the receiver to forward a message to agents matching a description (very rare).",
    "propose": "Offer specific slot(s)/terms for a meeting, to be accepted or rejected.",
    "proxy": "Ask the receiver to send a message to selected agents on the speaker's behalf (very rare).",
    "query-if": "Yes/no question ('Are you free Mon 14:00?').",
    "query-ref": "Wh-question ('Which meeting code?', 'What times are you free?') that is not a cfp.",
    "refuse": "Decline to PERFORM an action the speaker was asked or expected to do.",
    "reject-proposal": "Decline a proposal (e.g. a proposed slot).",
    "request": "Ask the receiver to perform an action ('Please send the invite').",
    "request-when": "Ask the receiver to perform an action once a condition holds.",
    "request-whenever": "Ask the receiver to perform an action every time a condition holds.",
    "subscribe": "Ask to be notified when something changes ('Let me know if anything changes').",
}

# Calendar tool actions agents talk about. respond_to_invite is split by response so
# accept vs decline is preserved without an extra field.
ACTIONS: Dict[str, str] = {
    "create_event": "create an event / send the invite",
    "update_event": "change an existing event (time, title, attendees)",
    "delete_event": "delete or cancel an event",
    "accept_invite": "accept a calendar invite",
    "decline_invite": "decline a calendar invite",
}

CLAIMS: Dict[str, str] = {
    "done": "the action has been performed ('Invite sent')",
    "planned": "the speaker will do something ('I'll send the invite', 'I'll update Ada'); "
               "action may be null if the planned thing is not a calendar action",
    "free": "the slot(s) are free for the agent the speaker talks about ('I'm free Mon 14:00', "
            "'I've cleared that hour')",
    "busy": "the slot(s) are taken / a conflict ('Mon 14:00 is taken')",
}

STATUSES = ["ok", "ambiguous", "untranslatable"]
