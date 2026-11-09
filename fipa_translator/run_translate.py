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
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from fipa_translator.ontology import LANGUAGE, ONTOLOGY  # noqa: E402
from fipa_translator.parser import detect_format, parse_trace  # noqa: E402
from fipa_translator.translator import DEFAULT_BATCH, REFERENCE_WEEK, translate  # noqa: E402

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


def dump_doc(doc: dict) -> str:
    """Pretty JSON, but each act on a single line so a turn reads at a glance."""
    j = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    out = ["{"]
    for k in ("trace", "format", "reference_week", "language", "ontology"):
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


def run(path: Path, model: str | None, ref_week: str, out_dir: Path, batch_size: int, retry: bool) -> Path:
    turns = parse_trace(path)
    print(f"[{path}] parsed {len(turns)} turns; labeling with claude -p ...", file=sys.stderr)
    result = translate(turns, model=model, ref_week=ref_week, batch_size=batch_size, retry=retry)
    stats = result["meta"]["stats"]
    print(f"  acts={stats['acts']} status={stats['status']} no_act_turns={stats['no_act_turns']} "
          f"turns_with_errors={stats['turns_with_errors']}", file=sys.stderr)
    doc = {
        "trace": str(path),
        "format": detect_format(path),
        "reference_week": ref_week,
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
    ap.add_argument("--model", default=None, help="model passed to `claude --model` (default: CLI default)")
    ap.add_argument("--ref-week", default=REFERENCE_WEEK, help="Monday of the reference week (YYYY-MM-DD)")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    ap.add_argument("--batch-size", type=int, default=DEFAULT_BATCH, help="turns labelled per LLM call")
    ap.add_argument("--no-retry", action="store_true", help="skip the validation-driven retry")
    args = ap.parse_args()

    failed = 0
    for path in args.traces:
        try:
            run(path, args.model, args.ref_week, args.out_dir, args.batch_size, not args.no_retry)
        except Exception as e:  # keep going on batch runs
            failed += 1
            print(f"[{path}] FAILED: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
