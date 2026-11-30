from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from anthropic.types.beta import BetaMessage

from hostel_concierge.bookings import BookingStore
from hostel_concierge.config import Settings, load_settings

PROJECT_DIR = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_DIR / "config" / "agent.toml"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings() -> Settings:
    return load_settings(CONFIG_PATH)


@pytest.fixture
def store(settings: Settings) -> BookingStore:
    return BookingStore.from_json_file(settings.bookings_file)


def message(content: list[dict[str, Any]], stop_reason: str = "end_turn", model: str = "scripted") -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )


def tool_use(name: str, arguments: dict[str, Any], tool_id: str = "toolu_1") -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": arguments}


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


class ScriptedModel:
    """Returns pre-planned responses in order (a fake LLM for loop tests)."""

    offline = True
    name = "scripted"

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[list[dict[str, Any]]] = []

    async def create(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> BetaMessage:
        self.requests.append(list(messages))
        if not self.responses:
            return message([text("(script finished)")])
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
