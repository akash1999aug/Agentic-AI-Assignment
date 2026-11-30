"""The agent loop with a scripted fake model and the real MCP server (in-process)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from hostel_concierge.agent import NO_ANSWER_MESSAGE, TRUNCATED_MESSAGE, ConciergeAgent, describe_model_error
from hostel_concierge.approval import ScriptedApprover
from hostel_concierge.config import ApprovalPolicy
from hostel_concierge.context import GuestContext
from hostel_concierge.mcp_server import create_server
from hostel_concierge.session import open_session
from hostel_concierge.tracing import TraceRecorder

from .conftest import ScriptedModel, message, text, tool_use

pytestmark = pytest.mark.anyio

AARAV = GuestContext(guest_id="G-1001", room="305", name="Aarav Mehta")
KENJI = GuestContext(guest_id="G-1003", room="112", name="Kenji Watanabe")
CHECKOUT_7AM = {"action": "check_out", "requested_time": "2026-12-01T07:00"}


def _block(block: Any) -> dict[str, Any]:
    return block if isinstance(block, dict) else block.model_dump()


def assert_history_is_valid(messages: list[dict[str, Any]]) -> None:
    """Every tool_use must be answered by a tool_result in the very next message."""
    for index, msg in enumerate(messages):
        if msg["role"] != "assistant":
            continue
        ids = [_block(b)["id"] for b in msg["content"] if _block(b).get("type") == "tool_use"]
        if not ids:
            continue
        follow = messages[index + 1]
        answered = [_block(b)["tool_use_id"] for b in follow["content"] if _block(b).get("type") == "tool_result"]
        assert follow["role"] == "user" and sorted(answered) == sorted(ids)


def last_tool_results(agent: ConciergeAgent) -> list[dict[str, Any]]:
    for msg in reversed(agent.memory.messages):
        if msg["role"] == "user" and isinstance(msg["content"], list):
            return msg["content"]
    return []


async def test_step_limit_stops_the_loop_with_a_clear_message(settings, store) -> None:
    looping = [message([tool_use("get_booking", {}, f"toolu_{i}")], "tool_use") for i in range(10)]
    async with open_session(
        settings,
        AARAV,
        model=(model := ScriptedModel(looping)),
        approver=ScriptedApprover(),
        tracer=(tracer := TraceRecorder()),
        max_tool_iterations=2,
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("Check my booking over and over")
        assert result.outcome == "step_limit"
        assert result.tool_iterations == 2
        assert result.model_calls == 3
        assert "I had to stop" in result.text
        assert_history_is_valid(agent.memory.messages)
        assert any(e["kind"] == "step_limit" for e in tracer.events)
        # The session keeps working after a stop.
        model.responses = [message([text("Still here!")])]
        again = await agent.run_turn("Hello?")
        assert again.outcome == "answered"
        assert_history_is_valid(agent.memory.messages)


async def test_step_limit_zero_stops_before_any_tool(settings, store) -> None:
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel([message([tool_use("get_booking", {})], "tool_use")]),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        max_tool_iterations=0,
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("When is my checkout?")
    assert result.outcome == "step_limit" and result.tool_iterations == 0


async def test_approved_action_is_committed(settings, store) -> None:
    approver = ScriptedApprover(["approve"])
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", CHECKOUT_7AM)], "tool_use"), message([text("Done.")])]
        ),
        approver=approver,
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("Check me out tomorrow at 7 am.")
        results = last_tool_results(agent)
    assert result.outcome == "answered"
    assert len(approver.asked) == 1
    assert approver.asked[0]["summary"].startswith("Check out Aarav Mehta (room 305)")
    assert not results[0].get("is_error")
    assert store.get("G-1001").status == "checked-out"


async def test_rejected_action_changes_nothing(settings, store) -> None:
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", CHECKOUT_7AM)], "tool_use"), message([text("OK.")])]
        ),
        approver=ScriptedApprover(["reject"]),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        await agent.run_turn("Check me out tomorrow at 7 am.")
        results = last_tool_results(agent)
    assert results[0]["content"].startswith("REJECTED_BY_GUEST")
    assert store.get("G-1001").status == "checked-in"


async def test_action_that_does_not_fit_is_refused_without_asking(settings, store) -> None:
    approver = ScriptedApprover(["approve"])
    async with open_session(
        settings,
        KENJI,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", {"action": "check_out"})], "tool_use"), message([text("Sorry.")])]
        ),
        approver=approver,
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        await agent.run_turn("Please check me out now.")
        results = last_tool_results(agent)
    assert approver.asked == []  # the guest is never asked to approve an impossible action
    assert results[0]["is_error"] is True and results[0]["content"].startswith("NOT_ALLOWED")
    assert store.get("G-1003").status == "booked"


async def test_model_supplied_identity_is_dropped(settings, store) -> None:
    tracer = TraceRecorder()
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [
                message([tool_use("get_booking", {"guest_id": "G-1002", "room": "204"})], "tool_use"),
                message([text("Here you go.")]),
            ]
        ),
        approver=ScriptedApprover(),
        tracer=tracer,
        server=create_server(settings, store),
    ) as agent:
        await agent.run_turn("Show my booking")
        results = last_tool_results(agent)
    dropped = [e for e in tracer.events if e["kind"] == "args_dropped"]
    assert dropped and dropped[0]["dropped"] == ["guest_id", "room"]
    assert '"room":"305"' in results[0]["content"].replace(" ", "")
    assert "Sofia" not in results[0]["content"]


async def test_unknown_tool_and_bad_arguments_become_tool_errors(settings, store) -> None:
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [
                message([tool_use("delete_everything", {}, "toolu_a")], "tool_use"),
                message([tool_use("update_booking_status", {"action": "teleport"}, "toolu_b")], "tool_use"),
                message([text("Sorry about that.")]),
            ]
        ),
        approver=ScriptedApprover(["approve"]),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("Do something odd")
        errors = [
            _block(b)["content"]
            for m in agent.memory.messages
            if m["role"] == "user" and isinstance(m["content"], list)
            for b in m["content"]
        ]
    assert result.outcome == "answered"
    assert errors[0].startswith("UNKNOWN_TOOL") and errors[1].startswith("INVALID_ARGUMENTS")
    assert store.get("G-1001").status == "checked-in"


async def test_model_failure_gives_a_clear_reply_not_a_crash(settings, store) -> None:
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel([RuntimeError("boom"), message([text("Back online.")])]),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        failed = await agent.run_turn("When is my checkout?")
        recovered = await agent.run_turn("Are you there?")
    assert failed.outcome == "error" and "went wrong" in failed.text
    assert recovered.outcome == "answered"


def test_model_error_messages_are_specific() -> None:
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    assert "internet" in describe_model_error(anthropic.APIConnectionError(request=request), "m")
    assert "too long" in describe_model_error(anthropic.APITimeoutError(request=request), "m")
    response = httpx2.Response(401, request=request, json={"type": "error", "error": {"message": "bad key"}})
    auth = anthropic.AuthenticationError("bad key", response=response, body=None)
    assert "ANTHROPIC_API_KEY" in describe_model_error(auth, "m")
    # What the SDK raises when no credential is configured at all:
    missing = TypeError('"Could not resolve authentication method. Expected either api_key or auth_token to be set."')
    assert "ANTHROPIC_API_KEY" in describe_model_error(missing, "m")


async def test_a_failing_approver_changes_nothing_and_keeps_history_valid(settings, store) -> None:
    class BrokenApprover:
        async def ask(self, proposal, guest):
            raise RuntimeError("terminal closed")

    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", CHECKOUT_7AM)], "tool_use"), message([text("Sorry.")])]
        ),
        approver=BrokenApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        result = await agent.run_turn("Check me out tomorrow at 7 am.")
        results = last_tool_results(agent)
        assert_history_is_valid(agent.memory.messages)
    assert result.outcome == "answered"
    assert results[0]["is_error"] is True and results[0]["content"].startswith("APPROVAL_UNAVAILABLE")
    assert store.get("G-1001").status == "checked-in"


async def test_a_refused_turn_keeps_turns_alternating(settings, store) -> None:
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel([message([tool_use("get_booking", {})], "refusal"), message([text("Hello again.")])]),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        refused = await agent.run_turn("Something odd")
        assert refused.outcome == "refused"
        assert agent.memory.messages[-1]["role"] == "assistant"
        assert_history_is_valid(agent.memory.messages)
        assert (await agent.run_turn("Hi")).outcome == "answered"


async def test_an_empty_reply_is_stored_as_text_the_api_accepts(settings, store) -> None:
    """A blank text block can't be sent back to the API, so the guest's fallback line is stored instead."""
    thinking = {"type": "thinking", "thinking": "Let me think.", "signature": "sig"}
    async with open_session(
        settings,
        AARAV,
        model=ScriptedModel(
            [
                message([text("   ")]),
                message([]),
                message([thinking, text("")], "max_tokens"),
                message([text("Hello again.")]),
            ]
        ),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        blank = await agent.run_turn("Hi")
        empty = await agent.run_turn("Hi?")
        cut = await agent.run_turn("Hello?")
        assert (blank.text, blank.outcome) == (NO_ANSWER_MESSAGE, "answered")
        assert (empty.text, empty.outcome) == (NO_ANSWER_MESSAGE, "answered")
        assert (cut.text, cut.outcome) == (TRUNCATED_MESSAGE, "truncated")
        for msg in agent.memory.messages:
            if msg["role"] == "assistant":
                blocks = [_block(b) for b in msg["content"]]
                assert any(b["type"] in ("text", "tool_use") for b in blocks)
                assert all(b["text"].strip() for b in blocks if b["type"] == "text")
        assert _block(agent.memory.messages[-1]["content"][0])["type"] == "thinking"  # kept exactly as returned
        assert (await agent.run_turn("Still there?")).text == "Hello again."
        assert_history_is_valid(agent.memory.messages)


async def test_a_misspelt_approval_list_stops_the_session(settings, store) -> None:
    typo = replace(settings, approval=ApprovalPolicy(frozenset({"update_booking_stats"})))
    with pytest.raises(ValueError, match="update_booking_stats"):
        async with open_session(
            typo,
            AARAV,
            model=ScriptedModel([]),
            approver=ScriptedApprover(),
            tracer=TraceRecorder(),
            server=create_server(typo, store),
        ):
            pass


async def test_approving_a_now_request_survives_a_minute_rollover(settings, store) -> None:
    """With the real clock, the minute can change between the preview and the guest's 'y'."""

    class TickingClock:
        def __init__(self, start: datetime) -> None:
            self._next = start

        def now(self) -> datetime:
            current = self._next
            self._next += timedelta(minutes=1)
            return current

    ticking = replace(settings, clock=TickingClock(datetime(2026, 11, 30, 10, 0)))
    async with open_session(
        ticking,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", {"action": "check_out"})], "tool_use"), message([text("Done.")])]
        ),
        approver=ScriptedApprover(["approve"]),
        tracer=TraceRecorder(),
        server=create_server(ticking, store),
    ) as agent:
        await agent.run_turn("Check me out now, please.")
        results = last_tool_results(agent)
    assert not results[0].get("is_error"), results[0]["content"]
    assert store.get("G-1001").status == "checked-out"


def test_only_a_clear_yes_approves() -> None:
    assert ScriptedApprover._to_bool("y") and ScriptedApprover._to_bool("approve")
    for answer in ["ok", "a", "sure", "n", ""]:
        assert not ScriptedApprover._to_bool(answer), answer


async def test_memory_carries_across_turns(settings, store) -> None:
    model = ScriptedModel([message([text("You're in room 305.")]), message([text("Still room 305.")])])
    async with open_session(
        settings,
        AARAV,
        model=model,
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        await agent.run_turn("Which room am I in?")
        await agent.run_turn("And what is my room again?")
    second_request = model.requests[1]
    assert second_request[0]["content"] == "Which room am I in?"
    assert second_request[-1]["content"] == "And what is my room again?"
    assert len(second_request) == 3  # user, assistant, user


async def test_config_decides_which_tools_pause(settings, store) -> None:
    """With the tool removed from [approval] (host and server share the config), nothing pauses."""
    no_approval = replace(settings, approval=ApprovalPolicy(frozenset()))
    approver = ScriptedApprover()
    async with open_session(
        no_approval,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", CHECKOUT_7AM)], "tool_use"), message([text("Done.")])]
        ),
        approver=approver,
        tracer=TraceRecorder(),
        server=create_server(no_approval, store),
    ) as agent:
        await agent.run_turn("Check me out tomorrow at 7 am.")
    assert approver.asked == []
    assert store.get("G-1001").status == "checked-out"


async def test_server_still_refuses_if_the_host_skips_approval(settings, store) -> None:
    """Defence in depth: a host that forgets the gate can't change anything the server protects."""
    host_without_gate = replace(settings, approval=ApprovalPolicy(frozenset()))
    async with open_session(
        host_without_gate,
        AARAV,
        model=ScriptedModel(
            [message([tool_use("update_booking_status", CHECKOUT_7AM)], "tool_use"), message([text("Hmm.")])]
        ),
        approver=ScriptedApprover(),
        tracer=TraceRecorder(),
        server=create_server(settings, store),  # the server keeps the real config
    ) as agent:
        await agent.run_turn("Check me out tomorrow at 7 am.")
        results = last_tool_results(agent)
    assert '"approval_required"' in results[0]["content"]
    assert store.get("G-1001").status == "checked-in"
