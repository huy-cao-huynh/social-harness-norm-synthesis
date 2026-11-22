"""Step 3: CLI entrypoint.

    python fipa_translator/run_translate.py <path_to_trace> [<path_to_trace> ...]

A trace is a social-harness transcript.json, a single moltzap-history.ndjson, or a
society-traces arm directory (all agents' moltzap logs merged and deduped).

Parses each trace, labels it with FIPA ACL acts (content language calendar-flat-v2)
via `claude -p`, validates the labels' form deterministically, and writes
fipa_translator/outputs/<trace_name>.acl.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from fipa_translator.ontology import LANGUAGE, ONTOLOGY  # noqa: E402
from fipa_translator.parser import detect_format, parse_trace, society_logs_dir  # noqa: E402
from fipa_translator.translator import (DEFAULT_BATCH, DEFAULT_EFFORT, DEFAULT_MODEL,  # noqa: E402
                                       REFERENCE_WEEK, translate)  # noqa: E402

OUTPUT_DIR = ROOT / "outputs"

SOURCE_INPUT = "input.json:slotMap.weekStart"
SOURCE_NEXT_MONDAY = "first-message+next-monday"
SOURCE_DEFAULT = "default"
SOURCE_OVERRIDE = "--ref-week"


def _arm_dir(path: Path) -> Optional[Path]:
    """The society-traces arm dir for an arm dir, its logs/ dir, or one agent's log."""
    logs = society_logs_dir(path)
    if logs is not None:
        return logs.parent
    parts = path.resolve().parts
    if "arms" in parts:
        i = parts.index("arms")
        if i + 1 < len(parts):
            return Path(*parts[: i + 2])
    return None


def next_monday(timestamp: str) -> str:
    """The first Monday strictly after the (UTC) date of an ISO timestamp."""
    d = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).date()
    return (d + timedelta(days=7 - d.weekday())).isoformat()


def infer_reference_week(path: Path, turns: List[dict],
                         override: Optional[str] = None) -> Tuple[str, str]:
    """Pick the trace's reference week (Monday, YYYY-MM-DD) and say where it came from.

    society-traces: the task's weekStart in the arm's input.json.
    social-harness transcripts: personas say "next week", so the Monday after the first message.
    """
    if override:
        return override, SOURCE_OVERRIDE
    fmt = detect_format(path)
    if fmt in ("moltzap-society", "moltzap"):
        arm = _arm_dir(path)
        if arm is not None and (arm / "input.json").exists():
            data = json.loads((arm / "input.json").read_text())
            week = data.get("spec", {}).get("grader", {}).get("inputs", {}).get("slotMap", {}).get("weekStart")
            if week:
                return week, SOURCE_INPUT
    elif fmt == "transcript" and turns:
        return next_monday(turns[0]["timestamp"]), SOURCE_NEXT_MONDAY
    return REFERENCE_WEEK, SOURCE_DEFAULT


def trace_name(path: Path) -> str:
    """Build a unique, readable name from the path (the raw filenames repeat across runs).

    society-traces/calendar/<scenario>/arms/<arm>[/logs]   (all agents merged)
        -> <scenario>__<arm>
    society-traces/calendar/<scenario>/arms/<arm>/logs/<agent>/moltzap-history.ndjson
        -> <scenario>__<arm>__<agent>
    social-harness-paper/runs/<experiment>/<run>/result/transcript.json
        -> <experiment>__<run>
    """
    parts = path.resolve().parts
    fmt = detect_format(path)
    if fmt == "moltzap-society" and "arms" in parts:
        i = parts.index("arms")
        return f"{parts[i - 1]}__{parts[i + 1]}"
    if fmt == "moltzap" and "arms" in parts:
        i = parts.index("arms")
        return f"{parts[i - 1]}__{parts[i + 1]}__{path.parent.name}"
    if "runs" in parts:
        i = parts.index("runs")
        return f"{parts[i + 1]}__{parts[i + 2]}"
    return path.stem


def dump_doc(doc: dict) -> str:
    """Pretty JSON, but each act on a single line so a turn reads at a glance."""
    j = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    out = ["{"]
    for k in ("trace", "format", "reference_week", "reference_week_source", "language", "ontology"):
        if k in doc:
            out.append(f"  {j(k)}: {j(doc[k])},")
    out.append('  "turns": [')
    for ti, t in enumerate(doc["turns"]):
        out.append("    {")
        fields = [f"      {j(k)}: {j(v)}" for k, v in t.items() if k != "acts"]
        acts = ",\n".join(f"        {j(a)}" for a in t["acts"])
        fields.append('      "acts": [' + (f"\n{acts}\n      ]" if acts else "]"))
        out.append(",\n".join(fields))
        out.append("    }" + ("," if ti < len(doc["turns"]) - 1 else ""))
    out.append("  ],")
    meta = json.dumps(doc["meta"], indent=2, ensure_ascii=False).replace("\n", "\n  ")
    out.append(f'  "meta": {meta}')
    out.append("}")
    return "\n".join(out) + "\n"


def run(path: Path, model: str | None, ref_week: str | None, out_dir: Path, batch_size: int, retry: bool,
        effort: str | None = None) -> Path:
    turns = parse_trace(path)
    ref_week, ref_source = infer_reference_week(path, turns, override=ref_week)
    print(f"[{path}] parsed {len(turns)} turns; reference week {ref_week} ({ref_source}); "
          f"labeling with claude -p ...", file=sys.stderr)
    result = translate(turns, model=model, ref_week=ref_week, batch_size=batch_size, retry=retry,
                       effort=effort)
    stats = result["meta"]["stats"]
    print(f"  acts={stats['acts']} status={stats['status']} no_act_turns={stats['no_act_turns']} "
          f"turns_with_errors={stats['turns_with_errors']}", file=sys.stderr)
    print(f"  cost=${result['meta']['total_cost_usd']} usage={result['meta']['total_usage']}", file=sys.stderr)
    doc = {
        "trace": str(path),
        "format": detect_format(path),
        "reference_week": ref_week,
        "reference_week_source": ref_source,
        "language": LANGUAGE,
        "ontology": ONTOLOGY,
        "turns": result["turns"],
        "meta": result["meta"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{trace_name(path)}.acl.json"
    out.write_text(dump_doc(doc))
    print(f"  wrote {out}", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("traces", nargs="+", type=Path)
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"model passed to `claude --model` (default: {DEFAULT_MODEL})")
    ap.add_argument("--ref-week", default=None,
                    help="Monday of the reference week (YYYY-MM-DD); overrides the per-trace week "
                         "(society-traces: input.json weekStart; social-harness: Monday after the first message)")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    ap.add_argument("--batch-size", type=int, default=DEFAULT_BATCH, help="turns labelled per LLM call")
    ap.add_argument("--effort", default=DEFAULT_EFFORT,
                    help=f"passed to `claude --effort`: low, medium, high (default: {DEFAULT_EFFORT})")
    ap.add_argument("--no-retry", action="store_true", help="skip the validation-driven retry")
    args = ap.parse_args()

    failed = 0
    for path in args.traces:
        try:
            run(path, args.model, args.ref_week, args.out_dir, args.batch_size, not args.no_retry, args.effort)
        except Exception as e:  # keep going on batch runs
            failed += 1
            print(f"[{path}] FAILED: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
