"""Offline tests for choosing the reference week per trace."""
import json
import tempfile
import unittest
from pathlib import Path

from fipa_translator.run_translate import (SOURCE_DEFAULT, SOURCE_INPUT, SOURCE_NEXT_MONDAY,
                                           SOURCE_OVERRIDE, infer_reference_week, next_monday)


class InferReferenceWeekTests(unittest.TestCase):
    def test_next_monday(self):
        self.assertEqual(next_monday("2026-09-03T20:13:46.287Z"), "2026-09-07")  # Thu
        self.assertEqual(next_monday("2026-09-04T01:27:21Z"), "2026-09-07")      # Fri
        self.assertEqual(next_monday("2026-09-07T09:00:00Z"), "2026-09-14")      # Mon -> following Mon

    def test_transcript_uses_monday_after_first_message(self):
        turns = [{"timestamp": "2026-09-03T20:13:46.287Z"}, {"timestamp": "2026-09-10T00:00:00Z"}]
        self.assertEqual(infer_reference_week(Path("x/transcript.json"), turns),
                         ("2026-09-07", SOURCE_NEXT_MONDAY))

    def test_society_arm_reads_input_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            arm = Path(tmp) / "calendar" / "scen" / "arms" / "model"
            log = arm / "logs" / "ada" / "moltzap-history.ndjson"
            log.parent.mkdir(parents=True)
            log.write_text("")
            (arm / "input.json").write_text(json.dumps(
                {"spec": {"grader": {"inputs": {"slotMap": {"weekStart": "2026-08-17"}}}}}))
            self.assertEqual(infer_reference_week(arm, []), ("2026-08-17", SOURCE_INPUT))
            self.assertEqual(infer_reference_week(arm / "logs", []), ("2026-08-17", SOURCE_INPUT))
            self.assertEqual(infer_reference_week(log, []), ("2026-08-17", SOURCE_INPUT))

    def test_society_arm_without_input_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            arm = Path(tmp) / "arms" / "model"
            (arm / "logs" / "ada").mkdir(parents=True)
            (arm / "logs" / "ada" / "moltzap-history.ndjson").write_text("")
            self.assertEqual(infer_reference_week(arm, [])[1], SOURCE_DEFAULT)

    def test_override_wins(self):
        turns = [{"timestamp": "2026-09-03T20:13:46Z"}]
        self.assertEqual(infer_reference_week(Path("x/transcript.json"), turns, override="2026-01-05"),
                         ("2026-01-05", SOURCE_OVERRIDE))


if __name__ == "__main__":
    unittest.main()
