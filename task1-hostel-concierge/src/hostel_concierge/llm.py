"""Model backends. The agent loop needs one method: create(system, tools, messages) -> BetaMessage.

AnthropicModel calls Claude through the official SDK. OfflineModel (offline_model.py) is a
deterministic stand-in with the same interface, used for tests and for trying the app without a key.
"""

from __future__ import annotations

from typing import Any, Protocol

from anthropic import AsyncAnthropic
from anthropic.types.beta import BetaMessage

from .config import AgentSettings

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ChatModel(Protocol):
    name: str
    offline: bool

    async def create(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> BetaMessage: ...


class AnthropicModel:
    """Claude via the Messages API (beta namespace, for the server-side refusal fallback)."""

    offline = False

    def __init__(self, settings: AgentSettings, client: AsyncAnthropic | None = None) -> None:
        self.settings = settings
        # Credentials come from the environment (ANTHROPIC_API_KEY, or an `ant auth login` profile).
        self.client = client if client is not None else AsyncAnthropic()
        self.name = settings.model

    def request_params(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> dict[str, Any]:
        thinking: dict[str, Any] = {"type": "adaptive"}  # Opus 5.5 always thinks; effort sets how much
        if self.settings.show_thinking:
            thinking["display"] = "summarized"
        params: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": self.settings.max_tokens,
            "system": system,
            "tools": tools,
            # At most one tool call per model turn: approvals and step counting stay strictly sequential.
            "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
            "messages": messages,
            "thinking": thinking,
            "output_config": {"effort": self.settings.effort},
            "cache_control": {"type": "ephemeral"},  # system prompt + tools are stable for the session
        }
        if self.settings.refusal_fallback:
            params["betas"] = [REFUSAL_FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def create(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> BetaMessage:
        params = self.request_params(system=system, tools=tools, messages=messages)
        return await self.client.beta.messages.create(**params)
