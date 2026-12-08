"""Runs the real runner, daemons and tau2 orchestrator with scripted LLMs instead of models.

No API key is needed: tau2's `generate` is replaced in the agent and user
simulator modules. The script reads the norm from its system prompt, so one
script serves every experiment:

    no norms (baseline)   the user asks, the agent answers, the user stops
                          with ###STOP###. Expect USER_STOP.
    tau-conversation      the user first writes prose (refused), then opens
    or tau-open           with an act; the agent replies; the user ends with
                          ###STOP###. Expect USER_STOP and one refusal.

With SCRIPT=fail the user only ever writes prose: expect USER_ERROR, three
refusals and harness_failure=user.

Usage: [SCRIPT=fail] uv run python tests/scripted_run.py <runner arguments>
"""

from __future__ import annotations

import os
import re
import sys

import tau2.agent.llm_agent as llm_agent
import tau2.user.user_simulator as user_simulator
from tau2.data_model.message import AssistantMessage

from tau2_harness import runner

FAIL = os.environ.get("SCRIPT") == "fail"
PROSE = "Hi, I need help with my reservation."


def _norm(messages) -> str | None:
    match = re.search(r"\(norm ([a-z0-9-]+)", messages[0].content)
    return match.group(1) if match else None


def _message(text: str) -> AssistantMessage:
    return AssistantMessage(role="assistant", content=text, cost=0.0)


def _user(model, messages, tools=None, call_name=None, **kwargs):
    """Plays the user. After role flipping, its own earlier messages have role assistant."""
    norm = _norm(messages)
    own = [m for m in messages if m.role == "assistant"]
    last = messages[-1].content or ""
    if norm is None:
        return _message(PROSE if not own else "Thanks, that is all. ###STOP###")
    if FAIL or not own:
        return _message(PROSE)
    if last.startswith("[Social Harness]"):
        return _message(f'(open :norm {norm} :text "{PROSE}")')
    return _message(f'(end :norm {norm} :text "Thanks, that is all." :signal "###STOP###")')


def _agent(model, messages, tools=None, call_name=None, **kwargs):
    norm = _norm(messages)
    text = "Sure. What is your user id?"
    if norm is None:
        return _message(text)
    act = "reply" if norm == "tau-conversation" else "say"
    return _message(f'({act} :norm {norm} :text "{text}")')


user_simulator.generate = _user
llm_agent.generate = _agent

if __name__ == "__main__":
    raise SystemExit(runner.main(sys.argv[1:]))
