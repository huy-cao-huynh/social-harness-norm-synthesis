"""The pass-through adapter: tau2's agent and user simulator, with every message they
send to each other checked by a Social Harness daemon.

The adapter never writes an act. Each side's LLM writes its whole message; the
adapter sends that text unchanged with the side's own token and delivers it only
if the daemon stored it. A refused message is not delivered: the daemon's
feedback goes back to the same LLM, which writes the message again. After
MAX_REFUSALS refusals in a row the side raises HarnessFailure, which
HarnessOrchestrator turns into tau2's AGENT_ERROR or USER_ERROR: tau2 then
finalizes and scores the simulation (0, as a premature end) and keeps its
transcript.

A check the daemon could not complete (reason `unavailable`: the decision
provider failed or timed out) says nothing about the message. The adapter sends
the same text again after each wait in UNAVAILABLE_RETRY_SECONDS, without asking
the LLM to rewrite it or counting a refusal. If every attempt is unavailable,
JudgeUnavailable ends the simulation as an error, blamed on neither side.

Tool calls stay inside tau2 and never reach the daemon. tau2's fixed opening
greeting is sent by its orchestrator, not by the agent, so it is not routed
either: the user's first message starts the norm's instance.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from tau2.agent.llm_agent import LLMAgent, LLMAgentState
from tau2.data_model.message import AssistantMessage, UserMessage
from tau2.data_model.simulation import TerminationReason
from tau2.orchestrator.orchestrator import Orchestrator
from tau2.user.user_simulator import UserSimulator
from tau2.user.user_simulator_base import UserState

from tau2_harness.daemon import ClientIdentity
from tau2_harness.mcp_client import McpClient

MAX_REFUSALS = 3
UNAVAILABLE_RETRY_SECONDS = (2, 4, 8)

Role = Literal["client", "server"]


class HarnessFailure(Exception):
    """A side had MAX_REFUSALS messages in a row refused; side is "agent" or "user"."""

    def __init__(self, side: Literal["agent", "user"]):
        super().__init__(f"the {side} had {MAX_REFUSALS} messages in a row refused")
        self.side = side


class JudgeUnavailable(Exception):
    """The daemon could not check a message after every retry; role is "client" or "server"."""

    def __init__(self, role: str):
        super().__init__(
            f"the {role}'s message could not be checked: the decision provider was "
            f"unavailable {len(UNAVAILABLE_RETRY_SECONDS) + 1} times"
        )
        self.role = role


class HarnessOrchestrator(Orchestrator):
    """tau2's orchestrator, ending a simulation as an agent or user error on HarnessFailure."""

    def step(self) -> None:
        try:
            super().step()
        except HarnessFailure as failure:
            self.done = True
            self.termination_reason = (
                TerminationReason.AGENT_ERROR if failure.side == "agent"
                else TerminationReason.USER_ERROR
            )


@dataclass
class Conversation:
    """One task's conversation between its client identity and the server agent."""

    server: McpClient
    client: ClientIdentity
    last_msg_id: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    harness_failure: str | None = None
    _prompts: dict[str, str] = field(default_factory=dict)

    def send(self, role: Role, text: str,
             usage: dict[str, Any] | None = None) -> tuple[bool, str]:
        """Sends text as role. Returns whether the daemon stored it, and its feedback if not.

        An unavailable check is retried with the same text (see the module
        documentation); JudgeUnavailable is raised when every attempt is
        unavailable. Every attempt is logged in events with its reason.

        usage is the token usage of the generation that wrote text. It is logged
        only on the attempt that settles the send, so that refused generations,
        which never reach tau2's trajectory, are counted once.
        """
        arguments: dict[str, Any] = {"text": text}
        if self.last_msg_id is not None:
            arguments["replyToMsgId"] = self.last_msg_id
        if role == "server":
            arguments["to"] = self.client.name
        mcp = self.server if role == "server" else self.client.client
        for wait in (*UNAVAILABLE_RETRY_SECONDS, None):
            result = mcp.call("send_message", arguments)
            passed = not result.is_error
            reason = None if passed else (result.structured or {}).get("reason")
            unavailable = reason == "unavailable"
            if passed:
                self.last_msg_id = result.structured["msgId"]
            self.events.append({
                "at": time.time(),
                "sender": role,
                "passed": passed,
                "msgId": self.last_msg_id if passed else None,
                "text": text,
                "reason": reason,
                "feedback": None if passed else result.text,
                "usage": None if unavailable else usage,
            })
            if not unavailable:
                return passed, result.text
            if wait is None:
                raise JudgeUnavailable(role)
            time.sleep(wait)
        raise AssertionError("unreachable")

    def norms_prompt(self, role: Role) -> str:
        """The system-prompt section that gives a side the server's norms, as that side reads them."""
        if role not in self._prompts:
            mcp = self.server if role == "server" else self.client.client
            description = next(
                t["description"] for t in mcp.list_tools() if t["name"] == "read_norms"
            )
            norms = mcp.call_ok("read_norms")["norms"]
            documents = "\n\n".join(n["document"].strip() for n in norms)
            other = "customer" if role == "server" else "agent"
            self._prompts[role] = (
                "<social_harness>\n"
                f"Every message you send to the {other} goes through a Social Harness "
                "server. It delivers a message only if the message follows the server's "
                "norms below; otherwise you are told why it was refused and you write it "
                f"again. In these norms you are the {role}. Tool calls are not affected.\n"
                f"{description}\n"
                "The harness supplies replyToMsgId for you: write only the act.\n"
                f"<norms>\n{documents}\n</norms>\n"
                "</social_harness>"
            )
        return self._prompts[role]


def refusal_note(other: str, feedback: str) -> str:
    return (
        f"[Social Harness] Your last message was not delivered to the {other}. "
        f"The server refused it: {feedback}\n"
        "Write your message again as one act that follows the norms."
    )


def _is_text_message(message: AssistantMessage | UserMessage) -> bool:
    return message.has_text_content() and not message.is_tool_call()


class HarnessAgent(LLMAgent):
    """tau2's LLM agent as the server agent of a Social Harness server."""

    def __init__(self, *args: Any, conversation: Conversation, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.conversation = conversation

    @property
    def system_prompt(self) -> str:
        return f"{super().system_prompt}\n\n{self.conversation.norms_prompt('server')}"

    def generate_next_message(
        self, message: Any, state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        reply = self._generate_next_message(message, state)
        refusals = 0
        while _is_text_message(reply):
            passed, feedback = self.conversation.send("server", reply.content, reply.usage)
            if passed:
                break
            refusals += 1
            state.messages.append(reply)
            if refusals >= MAX_REFUSALS:
                self.conversation.harness_failure = "agent"
                raise HarnessFailure("agent")
            note = UserMessage(role="user", content=refusal_note("customer", feedback))
            reply = self._generate_next_message(note, state)
        state.messages.append(reply)
        return reply, state


class HarnessUser(UserSimulator):
    """tau2's user simulator as a client of a Social Harness server."""

    def __init__(self, *args: Any, conversation: Conversation, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.conversation = conversation

    @property
    def system_prompt(self) -> str:
        return f"{super().system_prompt}\n\n{self.conversation.norms_prompt('client')}"

    def generate_next_message(
        self, message: Any, state: UserState
    ) -> tuple[UserMessage, UserState]:
        reply = self._generate_next_message(message, state)
        refusals = 0
        while _is_text_message(reply):
            passed, feedback = self.conversation.send("client", reply.content, reply.usage)
            if passed:
                break
            refusals += 1
            state.messages.append(reply)
            if refusals >= MAX_REFUSALS:
                self.conversation.harness_failure = "user"
                raise HarnessFailure("user")
            note = AssistantMessage(role="assistant", content=refusal_note("agent", feedback))
            reply = self._generate_next_message(note, state)
        state.messages.append(reply)
        return reply, state
