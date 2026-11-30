"""The agent host's MCP client: connects to the hostel MCP server and calls its tools.

The host is the MCP client. It spawns the server as a subprocess over stdio, lists the tools once
per session (so the tool list sent to Claude never changes mid-conversation), converts the MCP tool
schemas into Claude tool definitions, and calls tools with the guest context attached in `_meta`.
"""

from __future__ import annotations

import json
import re
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters

_ERROR_PREFIX = re.compile(r"^Error executing tool [^:]+:\s*")
_ERROR_CODE = re.compile(r"^([A-Z][A-Z_]{2,}):")


@dataclass(frozen=True)
class ToolOutcome:
    text: str
    structured: dict[str, Any] | None
    is_error: bool

    @property
    def error_code(self) -> str | None:
        if not self.is_error:
            return None
        match = _ERROR_CODE.match(self.text)
        return match.group(1) if match else "TOOL_ERROR"


def stdio_server_params(config_path: Path) -> StdioServerParameters:
    """Run the MCP server with the same interpreter (same virtualenv) and the same config file."""
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "hostel_concierge.mcp_server", "--config", str(config_path)],
    )


class HostelToolbox:
    """Owns the MCP client session for one chat session.

    `server` is either StdioServerParameters (a real subprocess) or an MCPServer object
    (in-process, used by the tests). Both go through the same MCP request path.
    """

    def __init__(self, server: Any, *, timeout_seconds: float = 20.0) -> None:
        self._server = server
        self._timeout = timeout_seconds
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None
        self.tools: list[Any] = []

    async def __aenter__(self) -> HostelToolbox:
        self._stack = AsyncExitStack()
        try:
            self._client = await self._stack.enter_async_context(
                Client(self._server, read_timeout_seconds=self._timeout)
            )
            listed = await self._client.list_tools()
        except BaseException:
            await self._stack.aclose()
            raise
        self.tools = sorted(listed.tools, key=lambda tool: tool.name)  # deterministic order
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None

    @property
    def tool_names(self) -> list[str]:
        return [tool.name for tool in self.tools]

    def claude_tools(self) -> list[dict[str, Any]]:
        """MCP tool definitions -> Claude Messages API tool definitions."""
        return [
            {"name": tool.name, "description": tool.description or "", "input_schema": tool.input_schema}
            for tool in self.tools
        ]

    def schema_for(self, name: str) -> dict[str, Any] | None:
        for tool in self.tools:
            if tool.name == name:
                return tool.input_schema
        return None

    def is_read_only(self, name: str) -> bool:
        for tool in self.tools:
            if tool.name == name:
                return bool(tool.annotations and tool.annotations.read_only_hint)
        return False

    async def call(self, name: str, arguments: dict[str, Any], meta: dict[str, Any]) -> ToolOutcome:
        if self._client is None:
            raise RuntimeError("HostelToolbox is not connected; use 'async with'.")
        try:
            result = await self._client.call_tool(name, arguments, meta=meta)
        except Exception as exc:  # timeouts, a crashed server, protocol errors
            return ToolOutcome(
                text=(
                    f"TOOL_UNAVAILABLE: The booking system did not respond ({type(exc).__name__}). "
                    "Please try again in a moment or contact the front desk."
                ),
                structured=None,
                is_error=True,
            )
        texts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
        text = "\n".join(texts).strip()
        structured = result.structured_content if isinstance(result.structured_content, dict) else None
        if result.is_error:
            text = _ERROR_PREFIX.sub("", text)
        elif not text and structured is not None:
            text = json.dumps(structured)
        return ToolOutcome(text=text, structured=structured, is_error=bool(result.is_error))
