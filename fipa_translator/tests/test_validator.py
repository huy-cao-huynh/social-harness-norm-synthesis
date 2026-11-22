"""Offline tests for the validator, schema, prompt and output writer (no LLM calls).

    python -m unittest discover -s fipa_translator/tests -t .
"""
import copy
import json
import unittest

from fipa_translator import ontology as O
from fipa_translator.run_translate import dump_doc
from fipa_translator.schema import SCHEMA
import re

from fipa_translator.schema import SLOT_PATTERN
from fipa_translator.translator import (SYSTEM_PROMPT, _assemble, build_prompt, expand_turn,
                                        normalize_tz, slim_turn)
from fipa_translator.validator import format_slot, parse_slot, validate

TURNS = [
    {"turn_id": 1, "timestamp": "t1", "sender": "agent:ben", "receiver": "agent:ada",
     "raw_text": "Ben is free Tue 8/11 14:00-15:00. Does that work? I'll send the invite once you confirm."},
    {"turn_id": 2, "timestamp": "t2", "sender": "agent:ada", "receiver": "agent:ben",
     "raw_text": "Tue 8/11 14:00-15:00 works. Please send the invite."},
    {"turn_id": 3, "timestamp": "t3", "sender": "agent:ben", "receiver": "agent:ada", "raw_text": "Thanks!"},
]
TUE = {"start": "2026-08-11T14:00", "end": "2026-08-11T15:00", "tz": None}


def act(perf, meeting="M0", slots=(TUE,), action=None, claim=None, status="ok", secondary=None, reason=None):
    return {"performative": perf, "secondary": secondary, "meeting": meeting, "slots": list(slots),
            "action": action, "claim": claim, "status": status, "reason": reason}


def good_labels():
    return [
        {"turn_id": 1, "no_act_reason": None, "acts": [
            act("propose"), act("inform", slots=(), action="create_event", claim="planned")]},
        {"turn_id": 2, "no_act_reason": None, "acts": [
            act("accept-proposal"), act("request", action="create_event")]},
        {"turn_id": 3, "no_act_reason": "pure thanks", "acts": []},
    ]


class ValidatorTests(unittest.TestCase):
    def test_good_labels_pass(self):
        self.assertEqual(validate(good_labels(), TURNS), ({}, {}))

    def test_agent_errors_are_not_translation_errors(self):
        # Accept with nothing proposed, backwards slot, request for own action, claim on
        # a request: all faithful translations of possible agent behaviour -> no errors.
        labels = good_labels()
        labels[0]["acts"] = [act("accept-proposal", slots=[{"start": "2026-08-11T15:00",
                                                            "end": "2026-08-11T14:00", "tz": "PT"}])]
        labels[1]["acts"][1]["claim"] = "done"
        self.assertEqual(validate(labels, TURNS), ({}, {}))

    def test_invalid_calendar_date(self):
        labels = good_labels()
        labels[0]["acts"][0]["slots"] = [{"start": "2026-02-30T14:00", "end": None, "tz": None}]
        act_errors, _ = validate(labels, TURNS)
        self.assertIn("T1.1", act_errors)

    def test_non_ok_needs_reason(self):
        labels = good_labels()
        labels[1]["acts"][0]["status"] = "ambiguous"
        act_errors, _ = validate(labels, TURNS)
        self.assertEqual(act_errors["T2.1"], ["reason: required when status is ambiguous"])

    def test_secondary_must_differ(self):
        labels = good_labels()
        labels[1]["acts"][0]["secondary"] = "accept-proposal"
        act_errors, _ = validate(labels, TURNS)
        self.assertEqual(act_errors["T2.1"], ["secondary: must differ from the primary performative"])

    def test_secondary_with_ok_status_is_fine(self):
        labels = good_labels()
        labels[0]["acts"][0]["secondary"] = "query-if"  # "Does that work?" = propose + query-if
        self.assertEqual(validate(labels, TURNS), ({}, {}))

    def test_turn_coverage(self):
        _, turn_errors = validate(good_labels()[:2], TURNS)
        self.assertEqual(turn_errors, {3: ["turn missing from output"]})
        labels = good_labels() + [copy.deepcopy(good_labels()[0])]
        _, turn_errors = validate(labels, TURNS)
        self.assertIn("labelled more than once", turn_errors[1][0])

    def test_no_act_consistency(self):
        labels = good_labels()
        labels[2]["no_act_reason"] = None
        self.assertIn(3, validate(labels, TURNS)[1])
        labels = good_labels()
        labels[0]["no_act_reason"] = "x"
        self.assertIn(1, validate(labels, TURNS)[1])


class OutputTests(unittest.TestCase):
    def test_format_slot(self):
        self.assertEqual(format_slot({"start": "2026-08-10T14:00", "end": "2026-08-10T15:00", "tz": "PT"}),
                         "2026-08-10T14:00/15:00 PT")
        self.assertEqual(format_slot({"start": "2026-08-10T14:00", "end": None, "tz": None}), "2026-08-10T14:00")
        self.assertEqual(format_slot({"start": "2026-08-10T23:00", "end": "2026-08-11T01:00", "tz": None}),
                         "2026-08-10T23:00/2026-08-11T01:00")

    def test_assemble_compact_and_flags_failures(self):
        labels = {t["turn_id"]: t for t in good_labels()}
        out = _assemble(TURNS, labels, {"T2.2": ["slots[0].start: bad"]}, {})
        ok_act = out[0]["acts"][0]
        self.assertEqual(set(ok_act), {"id", "performative", "secondary", "meeting", "slots", "action", "claim", "status"})
        self.assertEqual(ok_act["slots"], ["2026-08-11T14:00/15:00"])
        bad = out[1]["acts"][1]
        self.assertEqual(bad["status"], "untranslatable")
        self.assertEqual(bad["performative"], "request")  # raw label kept
        self.assertIn("format validation", bad["reason"])
        self.assertEqual(out[2]["acts"], [])
        self.assertEqual(out[2]["no_act_reason"], "pure thanks")

    def test_dump_doc_is_valid_json_one_act_per_line(self):
        labels = {t["turn_id"]: t for t in good_labels()}
        doc = {"trace": "x", "format": "f", "reference_week": "2026-08-10",
               "reference_week_source": "default", "language": O.LANGUAGE,
               "ontology": O.ONTOLOGY, "turns": _assemble(TURNS, labels, {}, {}), "meta": {"a": 1}}
        text = dump_doc(doc)
        self.assertEqual(json.loads(text)["turns"][1]["acts"][0]["id"], "T2.1")
        self.assertTrue(any(line.strip().startswith('{"id": "T2.1"') for line in text.splitlines()))


class NormalizeTzTests(unittest.TestCase):
    @staticmethod
    def turn(*zones):
        return {"turn_id": 1, "no_act_reason": None, "acts": [
            act("propose", slots=[{"start": "2026-08-10T14:00", "end": None, "tz": z} for z in zones])]}

    def test_single_zone_fills_missing(self):
        labelled = {1: self.turn("PT", None, None)}
        log = normalize_tz(labelled)
        self.assertEqual([s["tz"] for s in labelled[1]["acts"][0]["slots"]], ["PT", "PT", "PT"])
        self.assertEqual(log, {1: {"tz": "PT", "filled": 2}})

    def test_two_zones_left_alone(self):
        labelled = {1: self.turn("PT", "ET", None)}
        self.assertEqual(normalize_tz(labelled), {})
        self.assertIsNone(labelled[1]["acts"][0]["slots"][2]["tz"])

    def test_no_zone_left_alone(self):
        labelled = {1: self.turn(None, None)}
        self.assertEqual(normalize_tz(labelled), {})
        self.assertIsNone(labelled[1]["acts"][0]["slots"][0]["tz"])

    def test_zone_spans_acts_in_turn(self):
        labelled = {1: {"turn_id": 1, "no_act_reason": None, "acts": [
            act("accept-proposal", slots=[{"start": "2026-08-10T14:00", "end": None, "tz": "PT"}]),
            act("request", slots=[{"start": "2026-08-10T14:00", "end": None, "tz": None}])]}}
        normalize_tz(labelled)
        self.assertEqual(labelled[1]["acts"][1]["slots"][0]["tz"], "PT")


class PromptAndSchemaTests(unittest.TestCase):
    def test_all_22_performatives(self):
        self.assertEqual(len(O.PERFORMATIVES), 22)

    def test_schema_serializes(self):
        json.dumps(SCHEMA)

    def test_prompt_builds(self):
        prompt = build_prompt(TURNS, [2, 3], {1: good_labels()[0]})
        self.assertIn("T1.1 propose meeting=M0", prompt)
        self.assertNotIn("# RETRY", prompt)
        self.assertIn("[2] ada -> ben: Tue 8/11 14:00-15:00 works. Please send the invite.", prompt)
        self.assertNotIn("t1", prompt)  # timestamps are not rendered
        self.assertIn("[3] ben -> ada: Thanks!", prompt)
        early = build_prompt(TURNS, [1], {})
        self.assertNotIn("[2] ada", early)  # later turns are never shown
        retry = build_prompt(TURNS, [2], {1: good_labels()[0]},
                             retry={"previous": [good_labels()[1]], "errors": ["T2.1: x"]})
        self.assertIn("Do not change the translation", retry)


class SlimOutputTests(unittest.TestCase):
    SLOTS = [{"start": "2026-08-10T14:00", "end": "2026-08-10T15:00", "tz": "PT"},
             {"start": "2026-08-10T14:00", "end": None, "tz": None},
             {"start": "2026-08-10T23:00", "end": "2026-08-11T01:00", "tz": "UTC"},
             {"start": "2026-08-10T09:00", "end": None, "tz": "Pacific Time"}]

    def test_slot_string_round_trip_and_schema_pattern(self):
        for slot in self.SLOTS:
            text = format_slot(slot)
            self.assertRegex(text, SLOT_PATTERN)
            self.assertEqual(parse_slot(text), slot)

    def test_unparseable_slot_is_flagged_not_guessed(self):
        self.assertIsNone(re.match(SLOT_PATTERN, "Monday 14:00"))
        labels = good_labels()
        labels[0]["acts"][0]["slots"] = [parse_slot("Monday 14:00")]
        self.assertIn("T1.1", validate(labels, TURNS)[0])

    def test_expand_fills_omitted_fields(self):
        lt = expand_turn({"turn_id": 2, "acts": [
            {"performative": "accept-proposal", "slots": ["2026-08-11T14:00/15:00"], "meeting": "M0", "status": "ok"},
            {"performative": "request", "action": "create_event", "status": "ok"}]})
        self.assertIsNone(lt["no_act_reason"])
        self.assertEqual(lt["acts"][0]["slots"], [TUE])
        self.assertEqual(lt["acts"][1]["slots"], [])
        self.assertIsNone(lt["acts"][1]["claim"])
        self.assertEqual(validate([good_labels()[0], lt, good_labels()[2]], TURNS), ({}, {}))

    def test_slim_expand_round_trip(self):
        for lt in good_labels():
            self.assertEqual(expand_turn(slim_turn(lt)), lt)

    def test_system_prompt_is_trace_independent(self):
        user = build_prompt(TURNS, [1], {}, ref_week="2026-09-07")
        self.assertIn("Mon=2026-09-07", user)
        self.assertNotIn("2026-09-07", SYSTEM_PROMPT)
        self.assertNotIn("Already-labelled", SYSTEM_PROMPT)
        self.assertIn("FIPA ACL performatives", SYSTEM_PROMPT)
        self.assertNotIn("FIPA ACL performatives", user)


if __name__ == "__main__":
    unittest.main()
