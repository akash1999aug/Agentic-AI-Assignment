"""The offline test double (not an LLM) on phrasings beyond the reference prompts."""

from __future__ import annotations

from datetime import datetime

import pytest

from hostel_concierge.approval import ScriptedApprover
from hostel_concierge.context import GuestContext
from hostel_concierge.mcp_server import create_server
from hostel_concierge.offline_model import OfflineModel, requested_action, requested_time
from hostel_concierge.session import open_session
from hostel_concierge.tracing import TraceRecorder

pytestmark = pytest.mark.anyio

AARAV = GuestContext(guest_id="G-1001", room="305", name="Aarav Mehta")


async def converse(settings, store, prompts, approvals=()):
    async with open_session(
        settings,
        AARAV,
        model=OfflineModel(),
        approver=ScriptedApprover(approvals),
        tracer=TraceRecorder(),
        server=create_server(settings, store),
    ) as agent:
        return [await agent.run_turn(prompt) for prompt in prompts]


def test_requested_action() -> None:
    assert requested_action("Check me out tomorrow at 7 am.") == "check_out"
    assert requested_action("Can you check me in?") == "check_in"
    assert requested_action("I want to check out") == "check_out"
    assert requested_action("When is my checkout?") is None
    assert requested_action("Can I check in or out?") is None
    assert requested_action("Please check me in or out") is None
    assert requested_action("Am I checked in?") is None
    assert requested_action("Have I checked out yet") is None


def test_requested_time() -> None:
    now = datetime(2026, 11, 30, 10, 0)
    assert requested_time("Check me out tomorrow at 7 am.", now) == "2026-12-01T07:00"
    assert requested_time("Check me out on 2026-12-02", now) == "2026-12-02"
    assert requested_time("Check me out now", now) is None
    # Not a real date: passed on unchanged, so the booking system gives its clear INVALID_TIME error.
    assert requested_time("Check me out on 2026-02-30", now) == "2026-02-30"


async def test_unclear_requests_get_a_question(settings, store) -> None:
    for prompt in [
        "Can I check in or out?",
        "Please check me in or out",
        "I'd like to update my stay.",
        "Please change my booking status",
    ]:
        (reply,) = await converse(settings, store, [prompt])
        assert "check in or check out" in reply.text, prompt
        assert reply.tool_iterations == 0


async def test_unrelated_requests_are_declined(settings, store) -> None:
    for prompt in [
        "What's the weather today?",
        "Book me a taxi to the airport",
        "What is the date today?",
        "Recommend a restaurant near my room",
    ]:
        (reply,) = await converse(settings, store, [prompt])
        assert "I can only help with your Sunrise Hostel booking" in reply.text, prompt


async def test_status_questions_are_answered(settings, store) -> None:
    for prompt in ["Am I checked in?", "Have I checked out yet?", "Am I booked?", "What is my booking status?"]:
        (reply,) = await converse(settings, store, [prompt])
        assert reply.text == "Your booking status is checked in.", prompt
    (r1,) = await converse(settings, store, ["When is my checkout, and which room am I in?"])
    assert r1.text == "You're in room 305. Your checkout date is Thu 3 Dec 2026."  # no status unless asked


async def test_an_impossible_date_gets_the_booking_systems_answer(settings, store) -> None:
    (reply,) = await converse(settings, store, ["Please check me out on 2026-02-30."])
    assert "'2026-02-30' is not a date and time I understand" in reply.text
    assert "another time" in reply.text
    assert (reply.outcome, reply.tool_iterations) == ("answered", 2)
    assert store.get("G-1001").status == "checked-in"  # refused before any approval was asked


async def test_follow_ups_use_the_chat_memory(settings, store) -> None:
    first, follow_up = await converse(settings, store, ["Which room am I in?", "and my checkout date?"])
    assert "room 305" in first.text
    assert "Thu 3 Dec 2026" in follow_up.text and follow_up.tool_iterations == 0


async def test_memory_reflects_a_change_made_earlier_in_the_chat(settings, store) -> None:
    _, status = await converse(settings, store, ["Check me out tomorrow at 7 am.", "What is my status again?"], ["approve"])
    assert "checked out" in status.text
    assert status.tool_iterations == 0
