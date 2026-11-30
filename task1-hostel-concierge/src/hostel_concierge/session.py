"""Simulated login, and wiring one chat session together (model + MCP toolbox + agent)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, AsyncIterator

from .agent import ConciergeAgent
from .approval import Approver
from .bookings import BookingStore
from .config import Settings
from .context import GuestContext, normalize_room
from .llm import AnthropicModel, ChatModel
from .mcp_client import HostelToolbox, stdio_server_params
from .offline_model import OfflineModel
from .prompts import build_system_prompt
from .tracing import TraceRecorder

DEFAULT_GUEST_ID = "G-1001"  # Aarav Mehta, room 305: the guest used for the reference prompts


class LoginError(Exception):
    pass


def login(settings: Settings, guest_id: str, *, room: str | None = None, name: str | None = None) -> GuestContext:
    """Stand-in for the app's login. The app, not the chat, decides who the guest is.

    The mock data file doubles as the app's user directory. An unknown guest id together with --room
    simulates an account that is logged in but has no booking (to show the 'booking not found' path).
    """
    store = BookingStore.from_json_file(settings.bookings_file)
    booking = store.get(guest_id)
    if booking is not None:
        if room and normalize_room(room) != normalize_room(booking.room):
            raise LoginError(f"Guest {guest_id} is registered for room {booking.room}, not room {room}.")
        return GuestContext(guest_id=guest_id, room=normalize_room(booking.room), name=booking.name)
    if room:
        return GuestContext(guest_id=guest_id, room=normalize_room(room), name=name or "Guest")
    known = ", ".join(f"{b.guest_id} (room {b.room}, {b.status})" for b in store.all())
    raise LoginError(
        f"Unknown guest id '{guest_id}'. Known guests: {known}. "
        "To simulate a logged-in account that has no booking, also pass --room."
    )


def make_model(settings: Settings, *, offline: bool, model_name: str | None = None) -> ChatModel:
    if offline:
        return OfflineModel()
    agent_settings = replace(settings.agent, model=model_name) if model_name else settings.agent
    return AnthropicModel(agent_settings)


@asynccontextmanager
async def open_session(
    settings: Settings,
    guest: GuestContext,
    *,
    model: ChatModel,
    approver: Approver,
    tracer: TraceRecorder,
    max_tool_iterations: int | None = None,
    label: str = "chat",
    server: Any = None,
) -> AsyncIterator[ConciergeAgent]:
    """Start the MCP server (a subprocess unless `server` is given), connect, and build the agent."""
    limit = settings.agent.max_tool_iterations if max_tool_iterations is None else max_tool_iterations
    toolbox = HostelToolbox(
        server if server is not None else stdio_server_params(settings.config_path),
        timeout_seconds=settings.agent.tool_timeout_seconds,
    )
    async with toolbox:
        agent = ConciergeAgent(
            model=model,
            toolbox=toolbox,
            guest=guest,
            policy=settings.approval,
            approver=approver,
            system_prompt=build_system_prompt(guest, settings.clock.now()),  # fixed for the whole session
            max_tool_iterations=limit,
            tracer=tracer,
        )
        tracer.session_start(
            label=label,
            guest=guest,
            model=model.name,
            offline=model.offline,
            max_tool_iterations=limit,
            approval_tools=sorted(settings.approval.require_approval),
            tools=toolbox.tool_names,
        )
        yield agent
