"""Step 3: CLI entrypoint.

    python fipa_translator/run_translate.py <path_to_trace> [<path_to_trace> ...]

A trace is a social-harness transcript.json, a single moltzap-history.ndjson, or a
society-traces arm directory (all agents' moltzap logs merged and deduped).

Parses each trace, labels it with FIPA acts via `claude -p`, and writes
fipa_translator/outputs/<trace_name>.fipa.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from fipa_translator.parser import detect_format, parse_trace  # noqa: E402
from fipa_translator.translator import REFERENCE_WEEK, translate  # noqa: E402

OUTPUT_DIR = ROOT / "outputs"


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


def run(path: Path, model: str | None, ref_week: str, out_dir: Path) -> Path:
    turns = parse_trace(path)
    print(f"[{path}] parsed {len(turns)} turns; labeling with claude -p ...", file=sys.stderr)
    result = translate(turns, model=model, ref_week=ref_week)
    if result["meta"]["missing_turn_ids"]:
        print(f"  WARNING: no FIPA acts returned for turns {result['meta']['missing_turn_ids']}", file=sys.stderr)
    doc = {
        "trace": str(path),
        "format": detect_format(path),
        "reference_week": ref_week,
        "meta": result["meta"],
        "turns": result["turns"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{trace_name(path)}.fipa.json"
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"  wrote {out}", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("traces", nargs="+", type=Path)
    ap.add_argument("--model", default=None, help="model passed to `claude --model` (default: CLI default)")
    ap.add_argument("--ref-week", default=REFERENCE_WEEK, help="Monday of the reference week (YYYY-MM-DD)")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    args = ap.parse_args()

    failed = 0
    for path in args.traces:
        try:
            run(path, args.model, args.ref_week, args.out_dir)
        except Exception as e:  # keep going on batch runs
            failed += 1
            print(f"[{path}] FAILED: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
