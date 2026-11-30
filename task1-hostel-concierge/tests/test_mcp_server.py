"""The MCP server, exercised through a real MCP client connected in-process (no subprocess)."""

from __future__ import annotations

import json

import pytest
from mcp import Client

from hostel_concierge.context import APPROVAL_META_KEY, GuestContext
from hostel_concierge.mcp_server import create_server

pytestmark = pytest.mark.anyio

AARAV = GuestContext(guest_id="G-1001", room="305", name="Aarav Mehta")
KENJI = GuestContext(guest_id="G-1003", room="112", name="Kenji Watanabe")
NOBODY = GuestContext(guest_id="G-1999", room="501", name="Test Guest")


def _text(result) -> str:
    return "\n".join(block.text for block in result.content if getattr(block, "type", None) == "text")


async def test_exactly_two_tools_with_the_right_kinds(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {"get_booking", "update_booking_status"}
    assert tools["get_booking"].annotations.read_only_hint is True
    assert tools["update_booking_status"].annotations.read_only_hint is False
    assert tools["update_booking_status"].annotations.destructive_hint is True
    # Identity is never a parameter the model could fill in.
    assert set(tools["get_booking"].input_schema["properties"]) == {"room_number"}
    assert set(tools["update_booking_status"].input_schema["properties"]) == {"action", "requested_time"}
    assert tools["update_booking_status"].input_schema["required"] == ["action"]


async def test_get_booking_uses_the_context_from_meta(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        result = await client.call_tool("get_booking", {}, meta=AARAV.to_meta())
    assert not result.is_error
    assert result.structured_content["room"] == "305"
    assert result.structured_content["checkout_date"] == "2026-12-03"


async def test_no_context_means_no_data(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        result = await client.call_tool("get_booking", {})
    assert result.is_error
    assert "NO_SESSION" in _text(result)


async def test_other_rooms_are_blocked_by_the_context(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        denied = await client.call_tool("get_booking", {"room_number": "204"}, meta=AARAV.to_meta())
        allowed = await client.call_tool("get_booking", {"room_number": "Room 305"}, meta=AARAV.to_meta())
    assert denied.is_error
    assert "ACCESS_DENIED" in _text(denied)
    assert "Sofia" not in _text(denied)
    assert not allowed.is_error
    assert allowed.structured_content["room"] == "305"


async def test_identity_arguments_from_the_model_are_ignored(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        result = await client.call_tool("get_booking", {"guest_id": "G-1002", "room": "204"}, meta=AARAV.to_meta())
    payload = json.dumps(result.structured_content) if result.structured_content else _text(result)
    assert "Sofia" not in payload and '"204"' not in payload


async def test_booking_not_found(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        result = await client.call_tool("get_booking", {}, meta=NOBODY.to_meta())
    assert result.is_error
    assert "BOOKING_NOT_FOUND" in _text(result)


async def test_update_without_approval_only_previews(settings, store) -> None:
    args = {"action": "check_out", "requested_time": "2026-12-01T07:00"}
    async with Client(create_server(settings, store)) as client:
        no_approval = await client.call_tool("update_booking_status", args, meta=AARAV.to_meta())
        preview = await client.call_tool(
            "update_booking_status", args, meta={**AARAV.to_meta(), APPROVAL_META_KEY: {"phase": "preview"}}
        )
    for result in (no_approval, preview):
        assert not result.is_error
        assert result.structured_content["status"] == "approval_required"
        assert result.structured_content["changed"] is False
    assert store.get("G-1001").status == "checked-in"


async def test_commit_needs_the_matching_proposal(settings, store) -> None:
    args = {"action": "check_out", "requested_time": "2026-12-01T07:00"}
    async with Client(create_server(settings, store)) as client:
        preview = await client.call_tool(
            "update_booking_status", args, meta={**AARAV.to_meta(), APPROVAL_META_KEY: {"phase": "preview"}}
        )
        proposal_id = preview.structured_content["proposal"]["proposal_id"]
        wrong = await client.call_tool(
            "update_booking_status",
            args,
            meta={**AARAV.to_meta(), APPROVAL_META_KEY: {"phase": "commit", "approved": True, "proposal_id": "nope"}},
        )
        assert wrong.is_error and "APPROVAL_MISMATCH" in _text(wrong)
        assert store.get("G-1001").status == "checked-in"
        done = await client.call_tool(
            "update_booking_status",
            args,
            meta={**AARAV.to_meta(), APPROVAL_META_KEY: {"phase": "commit", "approved": True, "proposal_id": proposal_id}},
        )
    assert not done.is_error
    assert done.structured_content["status"] == "done"
    assert store.get("G-1001").status == "checked-out"


async def test_actions_that_do_not_fit_the_booking_are_refused(settings, store) -> None:
    async with Client(create_server(settings, store)) as client:
        not_arrived = await client.call_tool("update_booking_status", {"action": "check_out"}, meta=KENJI.to_meta())
        bad_time = await client.call_tool(
            "update_booking_status", {"action": "check_out", "requested_time": "soonish"}, meta=AARAV.to_meta()
        )
    assert not_arrived.is_error and "NOT_ALLOWED" in _text(not_arrived)
    assert bad_time.is_error and "INVALID_TIME" in _text(bad_time)
    assert store.get("G-1003").status == "booked"
