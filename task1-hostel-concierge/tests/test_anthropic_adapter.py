"""The real Claude adapter, run against a mocked HTTP transport (no network, no API key).

This checks what our code actually sends to the Messages API and that it reads the responses
correctly, including passing thinking blocks back unchanged and keeping system + tools frozen.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient

from hostel_concierge.approval import ScriptedApprover
from hostel_concierge.context import GuestContext
from hostel_concierge.llm import AnthropicModel
from hostel_concierge.mcp_server import create_server
from hostel_concierge.session import open_session
from hostel_concierge.tracing import TraceRecorder

pytestmark = pytest.mark.anyio

AARAV = GuestContext(guest_id="G-1001", room="305", name="Aarav Mehta")


def api_message(content: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    return {
        "id": "msg_mock",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1200, "output_tokens": 40},
    }


class MockMessagesAPI:
    def __init__(self, replies: list[tuple[int, dict[str, Any]]]) -> None:
        self.replies = list(replies)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        status, body = self.replies.pop(0)
        return httpx2.Response(status, json=body, headers={"request-id": "req_mock"})

    def body(self, index: int) -> dict[str, Any]:
        return json.loads(self.requests[index].content)


def make_model(settings, api: MockMessagesAPI) -> AnthropicModel:
    client = AsyncAnthropic(
        api_key="test-key",
        max_retries=0,
        http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(api)),
    )
    return AnthropicModel(settings.agent, client=client)


async def test_request_shape_and_tool_round_trip(settings, store) -> None:
    api = MockMessagesAPI(
        [
            (
                200,
                api_message(
                    [
                        {"type": "thinking", "thinking": "The guest wants room and checkout.", "signature": "sig-1"},
                        {"type": "tool_use", "id": "toolu_01", "name": "get_booking", "input": {}},
                    ],
                    "tool_use",
                ),
            ),
            (200, api_message([{"type": "text", "text": "You're in room 305; checkout is Thu 3 Dec."}], "end_turn")),
        ]
    )
    async with open_session(
        settings,
        AARAV,
        model=make_model(settings, api),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("When is my checkout, and which room am I in?")

    assert result.outcome == "answered"
    assert result.text == "You're in room 305; checkout is Thu 3 Dec."
    assert len(api.requests) == 2

    first, second = api.body(0), api.body(1)
    request = api.requests[0]
    assert request.url.path.endswith("/v1/messages")
    assert "server-side-fallback-2026-07-01" in request.headers.get("anthropic-beta", "")
    assert first["model"] == "claude-opus-5-5"
    assert first["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert first["output_config"] == {"effort": "medium"}
    assert first["fallbacks"] == "default"
    assert first["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert first["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "top_p", "top_k"} & set(first)
    assert [tool["name"] for tool in first["tools"]] == ["get_booking", "update_booking_status"]
    assert all("input_schema" in tool for tool in first["tools"])
    assert "guest_id" not in json.dumps(first["tools"])  # identity is not something the model can pass

    # The prompt prefix is frozen for the session (needed for replayed thinking and caching).
    assert second["system"] == first["system"] and second["tools"] == first["tools"]

    # The second request carries the assistant turn unchanged (thinking + signature) and the tool result.
    assistant = second["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["content"][0]["type"] == "thinking" and assistant["content"][0]["signature"] == "sig-1"
    tool_result = second["messages"][2]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "toolu_01"
    assert '"room":"305"' in tool_result["content"].replace(" ", "")


async def test_bad_api_key_is_reported_clearly(settings, store) -> None:
    api = MockMessagesAPI(
        [(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})]
    )
    async with open_session(
        settings,
        AARAV,
        model=make_model(settings, api),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("When is my checkout?")
    assert result.outcome == "error"
    assert "ANTHROPIC_API_KEY" in result.text


async def test_refusal_is_handled_before_reading_content(settings, store) -> None:
    refusal = api_message([], "refusal")
    refusal["stop_details"] = {"type": "refusal", "category": None, "explanation": None}
    api = MockMessagesAPI([(200, refusal)])
    async with open_session(
        settings,
        AARAV,
        model=make_model(settings, api),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("Something odd")
    assert result.outcome == "refused"
