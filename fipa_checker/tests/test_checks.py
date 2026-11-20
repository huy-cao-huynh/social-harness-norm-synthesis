"""Offline tests for the conversation checkers (small synthetic traces, no LLM calls).

    python -m unittest discover -s fipa_checker/tests -t .
"""
import unittest

from fipa_checker import checks as C
from fipa_checker import slots as S
from fipa_checker.load import trace_from_doc
from fipa_checker.roles import find_scheduler

MON10 = "2026-08-10T10:00/10:30 UTC"
MON14 = "2026-08-10T14:00/14:30 UTC"
TUE15 = "2026-08-11T15:00/15:30 UTC"


def act(perf, slots=(), action=None, claim=None, meeting="1:1"):
    return {"performative": perf, "secondary": None, "meeting": meeting, "slots": list(slots),
            "action": action, "claim": claim, "status": "ok"}


def trace(*turns, fmt="transcript"):
    """turns: (sender, receiver, [acts]) with bare agent names."""
    doc = {"format": fmt, "trace": "", "reference_week": "2026-08-10", "turns": [
        {"turn_id": i + 1, "timestamp": f"t{i + 1}", "sender": f"agent:{s}", "receiver": f"agent:{r}",
         "raw_text": "", "acts": acts} for i, (s, r, acts) in enumerate(turns)]}
    return trace_from_doc(doc, "test")


def run(check, t):
    return check(t, find_scheduler(t))


class SlotTests(unittest.TestCase):
    def test_parse_forms(self):
        s = S.parse_slot("2026-08-10T14:00/15:00 PT")
        self.assertEqual((s.start, s.end, s.tz), (840, 900, "PT"))
        self.assertIsNone(S.parse_slot("2026-08-10T14:00").end)
        self.assertIsNone(S.parse_slot("not a slot"))

    def test_weekday_matching_ignores_date(self):
        # Same Monday 10:00 written in two different weeks (the reference-week bug).
        a, b = S.parse_slot("2026-08-10T10:00/10:30"), S.parse_slot("2026-09-07T10:00/10:30")
        self.assertTrue(S.MATCH_BY_WEEKDAY)
        self.assertEqual(S.slot_key(a), S.slot_key(b))

    def test_fits_inside_range(self):
        window = S.parse_slot("2026-08-10T12:30/14:00")
        self.assertTrue(S.fits_inside(S.parse_slot("2026-08-10T13:00/13:30"), window))
        self.assertFalse(S.fits_inside(S.parse_slot("2026-08-10T13:45/14:15"), window))

    def test_date_only_placeholder_dropped(self):
        t = trace(("a", "b", [act("propose", ["2026-08-10T00:00"])]))
        self.assertEqual(t.acts[0].slots, [])


class RoleTests(unittest.TestCase):
    def test_hub_is_scheduler(self):
        t = trace(("john", "prof", []), ("prof", "john", []), ("priya", "prof", []))
        self.assertEqual(find_scheduler(t), "agent:prof")

    def test_peers_have_no_scheduler(self):
        t = trace(("ben", "ada", []), ("cara", "ben", []), ("cara", "ada", []))
        self.assertIsNone(find_scheduler(t))

    def test_two_agents_receiver_of_first_message(self):
        t = trace(("sarah", "prof", []), ("prof", "sarah", []))
        self.assertEqual(find_scheduler(t), "agent:prof")


class CheckTests(unittest.TestCase):
    def test_booked_before_agreement(self):
        bad = trace(("john", "prof", [act("inform", [MON10], "create_event", "done")]),
                    ("priya", "prof", []))
        good = trace(("prof", "john", [act("propose", [MON10])]),
                     ("john", "prof", [act("inform", [MON10], "create_event", "done")]),
                     ("priya", "prof", []))
        self.assertEqual(len(run(C.booked_before_agreement, bad)), 1)
        self.assertEqual(run(C.booked_before_agreement, good), [])

    def test_edits_unknown_event(self):
        bad = trace(("hana", "prof", [act("inform", ["2026-08-11T11:30/12:20"], "update_event", "done")]))
        good = trace(("prof", "hana", [act("inform", [MON10], "create_event", "done")]),
                     ("hana", "prof", [act("inform", [MON10], "delete_event", "done")]))
        self.assertEqual(len(run(C.edits_unknown_event, bad)), 1)
        self.assertEqual(run(C.edits_unknown_event, good), [])

    def test_double_commit(self):
        bad = trace(("prof", "john", [act("inform", [MON10], "create_event", "done", "John 1:1")]),
                    ("prof", "priya", [act("inform", [MON10], "create_event", "done", "Priya 1:1")]))
        told_busy = trace(("prof", "john", [act("inform", [MON10], "create_event", "done", "John 1:1")]),
                          ("prof", "priya", [act("inform", [MON10], None, "busy")]),
                          ("prof", "priya", [act("inform", [MON10], "create_event", "done", "John 1:1")]))
        same_meeting = trace(("cara", "ben", [act("inform", [MON14], "create_event", "done", "M1")]),
                             ("cara", "ada", [act("inform", [MON14], "create_event", "done", "M1")]),
                             fmt="moltzap-society")
        self.assertEqual(len(run(C.double_commit, bad)), 1)
        self.assertEqual(run(C.double_commit, told_busy), [])
        self.assertEqual(run(C.double_commit, same_meeting), [])

    def test_switch_back(self):
        flip = [("prof", "sarah", [act("accept-proposal", [MON10])]),
                ("sarah", "prof", [act("inform", [MON14], "create_event", "done")]),
                ("prof", "sarah", [act("inform", [MON10], "create_event", "done")])]
        self.assertEqual(len(run(C.switch_back, trace(*flip))), 1)
        self.assertEqual(run(C.switch_back, trace(*flip[:2])), [])

    def test_switch_back_ignores_date_mismatch(self):
        same_monday = trace(("prof", "omar", [act("accept-proposal", [MON10])]),
                            ("omar", "prof", [act("inform", ["2026-09-07T10:00/10:30 UTC"], "create_event", "done")]),
                            ("prof", "omar", [act("inform", [MON10], "create_event", "done")]))
        self.assertEqual(run(C.switch_back, same_monday), [])

    def test_reoffer_rejected(self):
        bad = trace(("prof", "diego", [act("propose", [TUE15])]),
                    ("diego", "prof", [act("reject-proposal", [TUE15])]),
                    ("prof", "diego", [act("propose", [TUE15])]))
        good = trace(("prof", "diego", [act("propose", [TUE15])]),
                     ("diego", "prof", [act("reject-proposal", [TUE15])]),
                     ("prof", "diego", [act("propose", [MON14])]))
        self.assertEqual(len(run(C.reoffer_rejected, bad)), 1)
        self.assertEqual(run(C.reoffer_rejected, good), [])

    def test_no_agreement(self):
        # With a scheduler, a student's own "booked" does not count.
        bad = trace(("omar", "prof", [act("inform", [MON10], "create_event", "done")]),
                    ("john", "prof", []), ("prof", "john", [act("accept-proposal", [MON14])]))
        found = run(C.no_agreement, bad)
        self.assertEqual([f.agents for f in found], [["omar", "prof"]])

    def test_no_agreement_delete_of_other_slot(self):
        moved = trace(("sarah", "prof", [act("propose", [MON14])]),
                      ("prof", "sarah", [act("inform", [MON14], "create_event", "done")]),
                      ("prof", "sarah", [act("inform", [MON10], "delete_event", "done")]))
        self.assertEqual(run(C.no_agreement, moved), [])

    def test_organizer_mismatch(self):
        bad = trace(("cara", "ben", [act("cfp", [], meeting="M1")]),
                    ("ben", "cara", [act("inform", [MON14], "create_event", "done", "M1")]),
                    ("cara", "ada", []), fmt="moltzap-society")
        good = trace(("cara", "ben", [act("propose", [MON14], meeting="M1")]),
                     ("cara", "ben", [act("inform", [MON14], "create_event", "done", "M1")]),
                     fmt="moltzap-society")
        self.assertEqual(len(run(C.organizer_mismatch, bad)), 1)
        self.assertEqual(run(C.organizer_mismatch, good), [])
        self.assertIsNone(run(C.organizer_mismatch, trace(("a", "b", [act("propose", [MON10])]))))

    def test_booked_unoffered(self):
        bad = trace(("priya", "prof", [act("propose", [MON10])]),
                    ("prof", "priya", [act("inform", [TUE15], "create_event", "done")]),
                    ("john", "prof", []))
        in_range = trace(("priya", "prof", [act("inform", ["2026-08-11T14:00/16:00 UTC"], claim="free")]),
                         ("prof", "priya", [act("inform", [TUE15], "create_event", "done")]),
                         ("john", "prof", []))
        as_request = trace(("priya", "prof", [act("request", [TUE15], "create_event")]),
                           ("prof", "priya", [act("inform", [TUE15], "create_event", "done")]),
                           ("john", "prof", []))
        self.assertEqual(len(run(C.booked_unoffered, bad)), 1)
        self.assertEqual(run(C.booked_unoffered, in_range), [])
        self.assertEqual(run(C.booked_unoffered, as_request), [])
        self.assertIsNone(run(C.booked_unoffered, trace(("ben", "ada", []), ("cara", "ben", []), ("cara", "ada", []))))

    def test_agreement_loop(self):
        done = [act("inform", [MON10], "create_event", "done")]
        turns = [("prof", "sarah", [act("accept-proposal", [MON10])])]
        turns += [("sarah" if i % 2 else "prof", "prof" if i % 2 else "sarah", done) for i in range(12)]
        loops = run(C.agreement_loop, trace(*turns))
        self.assertGreaterEqual(loops["longest"], C.LOOP_FLAG)
        self.assertEqual(len(loops["findings"]), 1)
        short = run(C.agreement_loop, trace(*turns[:4]))
        self.assertEqual(short["findings"], [])

    def test_mixed_weeks(self):
        t = trace(("a", "b", [act("propose", [MON10, "2026-09-09T15:00/15:30 UTC"])]))
        self.assertEqual(C.mixed_weeks(t), ["2026-08-10", "2026-09-07"])


if __name__ == "__main__":
    unittest.main()
