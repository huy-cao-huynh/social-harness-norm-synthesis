"""Run the conversation checks on translated traces.

    python -m fipa_checker.run_checks fipa_translator/outputs/*.acl.json

Writes reports/summary.csv (one row per trace) and reports/<trace>.findings.json
(where each failure happened). The original end-of-run grade is added to the CSV for
comparison only; no check uses it.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fipa_checker.checks import CHECKS, agreement_loop, mixed_weeks  # noqa: E402
from fipa_checker.load import Trace, load_trace  # noqa: E402
from fipa_checker.roles import find_scheduler  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
REPORT_DIR = Path(__file__).resolve().parent / "reports"
COLUMNS = (["trace", "source", "grader_result"] + list(CHECKS) +
           ["overall", "agreement_loop_share", "agreement_loop_longest", "mixed_weeks"])


# ---------------------------------------------------------------- original grade (reference only)

_harness_results = None


def grader_result(trace: Trace) -> str:
    """PASS/FAIL from the source's own end-of-run grading, or 'unknown'."""
    parts = trace.trace_path.replace("\\", "/").split("/")
    try:
        if trace.source == "harness" and "runs" in parts:
            global _harness_results
            if _harness_results is None:
                doc = json.loads((REPO / "social-harness-paper" / "results.json").read_text(encoding="utf-8"))
                _harness_results = {r["id"]: r["pass"] for c in doc["cells"] for r in c["runs"]}
            i = parts.index("runs")
            ok = _harness_results.get(f"{parts[i + 1]}/{parts[i + 2]}")
            return "unknown" if ok is None else ("PASS" if ok else "FAIL")
        if trace.source == "society" and "arms" in parts:
            i = parts.index("arms")
            arm = parts[i + 1]
            task_dir = REPO.joinpath(*parts[:i])
            with open(task_dir / "scores.tsv", encoding="utf-8") as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    if row["model"].split("/")[-1] == arm:
                        return "PASS" if row["legal"] == "True" else "FAIL"
    except (OSError, ValueError, KeyError, IndexError):
        pass
    return "unknown"


# ---------------------------------------------------------------- one trace

def check_trace(trace: Trace) -> dict:
    scheduler = find_scheduler(trace)
    results, findings = {}, []
    for name, fn in CHECKS.items():
        got = fn(trace, scheduler)
        if got is None:
            results[name] = "N/A"
        else:
            results[name] = "FAIL" if got else "PASS"
            findings.extend(got)
    loops = agreement_loop(trace, scheduler)
    findings.extend(loops["findings"])
    weeks = mixed_weeks(trace)
    overall = "FAIL" if "FAIL" in results.values() else "PASS"
    return {
        "trace": trace.name,
        "source": trace.source,
        "scheduler": scheduler.split(":", 1)[-1] if scheduler else None,
        "reference_week": trace.reference_week,
        "grader_result": grader_result(trace),
        "results": results,
        "overall": overall,
        "agreement_loop": {k: v for k, v in loops.items() if k != "findings"},
        "slot_weeks": weeks,
        "mixed_weeks": len(weeks) > 1,
        "findings": [f.to_dict() for f in sorted(findings, key=lambda f: (f.turn_id, f.check))],
    }


def csv_row(report: dict) -> dict:
    row = {"trace": report["trace"], "source": report["source"], "grader_result": report["grader_result"]}
    row.update(report["results"])
    row["overall"] = report["overall"]
    row["agreement_loop_share"] = report["agreement_loop"]["share"]
    row["agreement_loop_longest"] = report["agreement_loop"]["longest"]
    row["mixed_weeks"] = "yes" if report["mixed_weeks"] else "no"
    return row


# ---------------------------------------------------------------- CLI

def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="*.acl.json files (globs allowed)")
    ap.add_argument("--out-dir", type=Path, default=REPORT_DIR)
    args = ap.parse_args(argv)

    paths = sorted({Path(p) for pattern in args.files for p in (glob.glob(pattern) or [pattern])})
    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in paths:
        report = check_trace(load_trace(path))
        (args.out_dir / f"{report['trace']}.findings.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        rows.append(csv_row(report))

    with open(args.out_dir / "summary.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    fails = Counter(name for r in rows for name in CHECKS if r[name] == "FAIL")
    agree = sum(1 for r in rows if r["grader_result"] == r["overall"])
    known = sum(1 for r in rows if r["grader_result"] != "unknown")
    print(f"{len(rows)} traces -> {args.out_dir / 'summary.csv'}")
    print("traces failing each check: " + ", ".join(f"{n}={fails[n]}" for n in CHECKS))
    print(f"overall FAIL: {sum(r['overall'] == 'FAIL' for r in rows)}; "
          f"matches original grade: {agree}/{known}; mixed weeks: {sum(r['mixed_weeks'] == 'yes' for r in rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
