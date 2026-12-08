"""A synchronous MCP client for one daemon identity.

tau2 runs agents synchronously, so this speaks MCP's streamable HTTP transport
directly with httpx instead of the asynchronous MCP SDK. It supports only what
the adapter needs: initialize, tools/list and tools/call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

PROTOCOL_VERSION = "2025-06-18"


@dataclass
class ToolResult:
    """The result of one tools/call: is_error is true when the daemon refused it."""

    is_error: bool
    text: str
    structured: dict[str, Any] | None


class McpClient:
    """One authenticated MCP session with a daemon, as the owner of `token`."""

    def __init__(self, url: str, token: str, timeout: float = 120.0):
        self._url = url
        self._http = httpx.Client(timeout=timeout)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        self._next_id = 1
        init = self._post(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "tau2-harness", "version": "0.1.0"},
            },
        )
        self._headers["MCP-Protocol-Version"] = init.get(
            "protocolVersion", PROTOCOL_VERSION
        )
        self._notify("notifications/initialized")

    def close(self) -> None:
        self._http.close()

    def list_tools(self) -> list[dict[str, Any]]:
        return self._post("tools/list", {})["tools"]

    def call(self, tool: str, arguments: dict[str, Any] | None = None) -> ToolResult:
        result = self._post("tools/call", {"name": tool, "arguments": arguments or {}})
        text = "\n".join(
            part.get("text", "") for part in result.get("content", [])
            if part.get("type") == "text"
        )
        return ToolResult(
            is_error=bool(result.get("isError")),
            text=text,
            structured=result.get("structuredContent"),
        )

    def call_ok(self, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Calls a tool that must succeed and returns its structured result."""
        result = self.call(tool, arguments)
        if result.is_error or result.structured is None:
            raise RuntimeError(f"{tool} failed: {result.text}")
        return result.structured

    def _post(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        response = self._http.post(
            self._url,
            headers=self._headers,
            json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        )
        response.raise_for_status()
        if session := response.headers.get("mcp-session-id"):
            self._headers["Mcp-Session-Id"] = session
        message = _response_message(response, request_id)
        if "error" in message:
            raise RuntimeError(f"MCP {method} error: {message['error']}")
        return message["result"]

    def _notify(self, method: str) -> None:
        response = self._http.post(
            self._url,
            headers=self._headers,
            json={"jsonrpc": "2.0", "method": method},
        )
        response.raise_for_status()


def _response_message(response: httpx.Response, request_id: int) -> dict[str, Any]:
    """Finds the JSON-RPC response in a JSON body or an event stream."""
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        for line in response.text.splitlines():
            if line.startswith("data:"):
                message = json.loads(line[5:].strip())
                if message.get("id") == request_id:
                    return message
        raise RuntimeError("the event stream held no response to the request")
    return response.json()
