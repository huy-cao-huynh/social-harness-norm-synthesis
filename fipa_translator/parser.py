"""Step 1: deterministic pre-parser.

Turns a raw trace file into a flat list of turns:
    {turn_id, timestamp, sender, receiver, raw_text}

Supported formats:
  * moltzap-society -- society-traces/.../arms/<arm>/ (or its logs/ dir)
                (all agents' moltzap logs merged into one global conversation)
  * moltzap  -- society-traces/.../logs/<agent>/moltzap-history.ndjson
                (one agent's local view; the local agent is the <agent> dir name)
  * transcript -- social-harness-paper/runs/<exp>/<run>/result/transcript.json
                (global message list)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Union

Receiver = Union[str, List[str]]


def normalize_agent(raw: str) -> str:
    """Map agent IDs to the canonical "agent:<name>" form.

    "agent:ben" -> "agent:ben", "ben" -> "agent:ben", "priya-agent" -> "agent:priya"
    """
    name = raw.strip()
    if name.startswith("agent:"):
        name = name[len("agent:"):]
    if name.endswith("-agent"):
        name = name[: -len("-agent")]
    return f"agent:{name.lower()}"


def detect_format(path: Path) -> str:
    if society_logs_dir(path):
        return "moltzap-society"
    if path.name.endswith(".ndjson"):
        return "moltzap"
    if path.suffix == ".json":
        return "transcript"
    raise ValueError(f"Cannot detect trace format for {path}")


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content if part.get("type") == "text")


def _receiver(ids: List[str]) -> Receiver:
    normed = [normalize_agent(r) for r in ids]
    return normed[0] if len(normed) == 1 else normed


def parse_moltzap(path: Path, local_agent: Optional[str] = None) -> List[dict]:
    local = normalize_agent(local_agent or path.parent.name)
    turns = []
    with path.open() as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            kind = rec.get("kind")
            if kind == "outbound":
                # Only messages that were actually delivered count as turns.
                if rec.get("outcome", {}).get("kind") != "sent":
                    continue
                sender = local
                receiver = normalize_agent(rec["input"]["to"])
                text = rec["input"]["text"]
            elif kind == "inbound":
                msg = rec["item"]["message"]
                sender = normalize_agent(msg["sender"])
                receiver = local
                text = _content_text(msg.get("content", []))
            else:
                continue
            turns.append({"timestamp": rec["at"], "sender": sender, "receiver": receiver, "raw_text": text})
    return _number(turns)


def parse_moltzap_society(logs_dir: Path) -> List[dict]:
    """Merge every agent's moltzap log under logs_dir into one global conversation.

    Each delivered message shows up twice (sender's outbound, receiver's inbound)
    with the same postId, so we dedupe on postId. The sender-side timestamp wins.
    """
    by_post: Dict[str, dict] = {}
    for path in sorted(logs_dir.glob("*/moltzap-history.ndjson")):
        local = normalize_agent(path.parent.name)
        with path.open() as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("kind") == "outbound":
                    if rec.get("outcome", {}).get("kind") != "sent":
                        continue
                    for post_id in rec["outcome"].get("postIds", []):
                        # Outbound is authoritative: overwrite any inbound copy seen first.
                        by_post[post_id] = {
                            "timestamp": rec["at"],
                            "sender": local,
                            "receiver": normalize_agent(rec["input"]["to"]),
                            "raw_text": rec["input"]["text"],
                        }
                elif rec.get("kind") == "inbound":
                    msg = rec["item"]["message"]
                    by_post.setdefault(msg["postId"], {
                        "timestamp": rec["at"],
                        "sender": normalize_agent(msg["sender"]),
                        "receiver": local,
                        "raw_text": _content_text(msg.get("content", [])),
                    })
    if not by_post:
        raise ValueError(f"No */moltzap-history.ndjson logs under {logs_dir}")
    return _number(sorted(by_post.values(), key=lambda t: t["timestamp"]))


def society_logs_dir(path: Path) -> Optional[Path]:
    """Return the logs/ dir if path is a society-traces arm dir or its logs/ dir."""
    for cand in (path, path / "logs"):
        if cand.is_dir() and any(cand.glob("*/moltzap-history.ndjson")):
            return cand
    return None


def parse_transcript(path: Path) -> List[dict]:
    messages = json.loads(path.read_text())
    messages.sort(key=lambda m: m.get("seq", 0))
    turns = [
        {
            "timestamp": m["createdAt"],
            "sender": normalize_agent(m["sender"]["id"]),
            "receiver": _receiver([r["id"] for r in m["recipients"]]),
            "raw_text": m["text"],
        }
        for m in messages
    ]
    return _number(turns)


def _number(turns: List[dict]) -> List[dict]:
    return [{"turn_id": i, **t} for i, t in enumerate(turns, start=1)]


def parse_trace(path: Union[str, Path], local_agent: Optional[str] = None) -> List[dict]:
    path = Path(path)
    fmt = detect_format(path)
    if fmt == "moltzap-society":
        return parse_moltzap_society(society_logs_dir(path))
    if fmt == "moltzap":
        return parse_moltzap(path, local_agent)
    return parse_transcript(path)


if __name__ == "__main__":
    print(json.dumps(parse_trace(sys.argv[1]), indent=2, ensure_ascii=False))
