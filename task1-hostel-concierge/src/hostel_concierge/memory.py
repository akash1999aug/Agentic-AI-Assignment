"""Short-term memory: the message history of one chat session.

Append-only on purpose. Claude Opus 5.5 returns thinking blocks that must be passed back
unchanged, and they stay valid only while every earlier message is byte-identical. So nothing here
edits or drops earlier messages; even the step-limit and error paths only append.
"""

from __future__ import annotations

from typing import Any


class SessionMemory:
    def __init__(self) -> None:
        self._messages: list[dict[str, Any]] = []

    @property
    def messages(self) -> list[dict[str, Any]]:
        """The live history sent to the model on every call. Do not mutate from outside."""
        return self._messages

    def add_user_text(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})

    def add_assistant(self, content: list[Any]) -> None:
        # Keep the SDK content blocks exactly as returned (text, thinking, tool_use, ...).
        self._messages.append({"role": "assistant", "content": list(content)})

    def add_tool_results(self, results: list[dict[str, Any]]) -> None:
        # All results for one assistant turn go back in ONE user message.
        self._messages.append({"role": "user", "content": results})

    def guest_messages(self) -> list[str]:
        return [m["content"] for m in self._messages if m["role"] == "user" and isinstance(m["content"], str)]

    def __len__(self) -> int:
        return len(self._messages)
