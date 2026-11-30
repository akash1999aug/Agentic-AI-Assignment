"""Sunrise Hostel MCP server: exactly two tools, served over stdio.

    get_booking            basic, read-only: runs without approval
    update_booking_status  changes the booking: requires the guest's approval (config [approval])

Identity is never a tool argument. The guest id and room arrive in the MCP request `_meta`
(key "sunrise/guest_context"), put there by the agent host from the logged-in session. The model
cannot write `_meta`, so it cannot choose whose booking is read or changed.

Approval protocol for update_booking_status (also via `_meta`, key "sunrise/approval"):
    {"phase": "preview"}                                   -> validate and describe, never change
    {"phase": "commit", "approved": true, "proposal_id": X} -> apply, if X matches the current proposal
    (no approval key)                                      -> treated like a preview, because the
                                                              config says this tool needs approval

Run standalone:  python -m hostel_concierge.mcp_server --config config/agent.toml
"""

from __future__ import annotations

import argparse
import logging
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .bookings import (
    Booking,
    BookingStore,
    DomainError,
    apply_proposal,
    build_proposal,
    check_transition,
    is_immediate_request,
    resolve_requested_time,
)
from .config import Settings, load_settings
from .context import APPROVAL_META_KEY, GuestContext, normalize_room

SERVER_NAME = "sunrise-hostel"
GET_BOOKING = "get_booking"
UPDATE_BOOKING_STATUS = "update_booking_status"

GET_BOOKING_DESCRIPTION = (
    "Read-only lookup of the logged-in guest's own booking: room number, check-in date, checkout date, "
    "number of nights and status (booked / checked-in / checked-out). Call this whenever the guest asks "
    "about their room, dates or booking status, and always before update_booking_status. The guest's "
    "identity comes from the app session automatically; never ask the guest for an id or a room number. "
    "If the guest asks about a specific room number, pass it as room_number: the tool checks whether that "
    "room belongs to the logged-in guest and refuses otherwise."
)

UPDATE_BOOKING_STATUS_DESCRIPTION = (
    "Check the logged-in guest in or out. This changes the booking, so the app pauses and shows the guest "
    "the exact proposed change to approve or reject before anything happens. Do not ask the guest for "
    "confirmation yourself; call this tool once the guest has clearly asked for check-in or checkout. "
    "Call get_booking first. If the guest has not said whether they want check-in or checkout, ask them "
    "instead of calling this tool. action is 'check_in' or 'check_out'. requested_time is when it should "
    "take effect, as ISO 8601 hostel local time (for example 2026-12-01T07:00); omit it for 'now'. The tool "
    "refuses actions that don't fit the booking (for example a checkout before arrival) and explains why."
)

logger = logging.getLogger("hostel_concierge.mcp_server")


class BookingView(BaseModel):
    guest_name: str
    room: str
    check_in_date: str
    checkout_date: str
    nights: int
    status: str
    checked_in_at: str | None = None
    checked_out_at: str | None = None


class ProposalView(BaseModel):
    proposal_id: str
    action: str
    guest_name: str
    room: str
    effective_at: str
    from_status: str
    to_status: str
    summary: str
    notes: list[str]


class StatusChangeResult(BaseModel):
    status: Literal["approval_required", "done"]
    changed: bool
    message: str
    proposal: ProposalView
    booking: BookingView | None = None


def _request_meta(ctx: Context) -> dict[str, Any]:
    meta = ctx.request_context.meta
    return dict(meta) if meta else {}


def create_server(settings: Settings, store: BookingStore | None = None) -> MCPServer:
    """Build the MCP server. Pass `store` to share state with a test."""
    store = store if store is not None else BookingStore.from_json_file(settings.bookings_file)
    server = MCPServer(
        name=SERVER_NAME,
        instructions=(
            "Booking tools for the logged-in Sunrise Hostel guest. The guest identity is taken from the "
            "request _meta key 'sunrise/guest_context', never from tool arguments."
        ),
        log_level="WARNING",  # stdout is the protocol channel; keep stderr quiet in the chat window
    )

    def require_guest(ctx: Context) -> GuestContext:
        guest = GuestContext.from_meta(_request_meta(ctx))
        if guest is None:
            raise ToolError(
                "NO_SESSION: No logged-in guest was attached to this request, so no booking can be read or changed."
            )
        return guest

    def require_booking(guest: GuestContext) -> Booking:
        booking = store.get(guest.guest_id)
        if booking is None:
            raise ToolError(
                "BOOKING_NOT_FOUND: There is no booking linked to this guest account. "
                "The guest should contact the front desk."
            )
        if normalize_room(booking.room) != guest.room:
            raise ToolError(
                "SESSION_MISMATCH: The session's room does not match the booking on file. "
                "The guest should contact the front desk."
            )
        return booking

    @server.tool(
        name=GET_BOOKING,
        title="Look up my booking",
        description=GET_BOOKING_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Look up my booking",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_booking(
        ctx: Context,
        room_number: Annotated[
            str | None,
            Field(
                description=(
                    "Only if the guest explicitly mentioned a room number. "
                    "Leave empty to look up the guest's own booking."
                )
            ),
        ] = None,
    ) -> BookingView:
        guest = require_guest(ctx)
        if room_number is not None and str(room_number).strip():
            asked = normalize_room(str(room_number))
            if asked != guest.room:
                logger.info("blocked get_booking for room %s (session room %s)", asked, guest.room)
                raise ToolError(
                    f"ACCESS_DENIED: For privacy, guests can only see the booking linked to their own login "
                    f"(room {guest.room}). Room {asked} is not part of this guest's booking, so no details "
                    "about it can be shared."
                )
        booking = require_booking(guest)
        return BookingView(**booking.to_public_dict())

    @server.tool(
        name=UPDATE_BOOKING_STATUS,
        title="Check me in or out (needs my approval)",
        description=UPDATE_BOOKING_STATUS_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Check me in or out (needs my approval)",
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def update_booking_status(
        ctx: Context,
        action: Annotated[
            Literal["check_in", "check_out"],
            Field(description="'check_in' or 'check_out'."),
        ],
        requested_time: Annotated[
            str | None,
            Field(
                description=(
                    "When it should take effect, as ISO 8601 hostel local time, e.g. 2026-12-01T07:00. "
                    "Omit for 'now'."
                )
            ),
        ] = None,
    ) -> StatusChangeResult:
        guest = require_guest(ctx)
        booking = require_booking(guest)
        now = settings.clock.now()
        try:
            when = resolve_requested_time(action, requested_time, now)
            check_transition(booking, action, when)
        except DomainError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from None

        proposal = build_proposal(booking, action, when, immediate=is_immediate_request(requested_time, now))
        view = ProposalView(**proposal.to_public_dict())
        approval = _request_meta(ctx).get(APPROVAL_META_KEY)
        approval = approval if isinstance(approval, dict) else {}
        phase = approval.get("phase")

        preview = StatusChangeResult(
            status="approval_required",
            changed=False,
            message=(
                "Nothing has changed. The guest must approve this exact proposal in the app before it is applied."
            ),
            proposal=view,
        )
        if phase == "preview":
            return preview
        if settings.approval.requires_approval(UPDATE_BOOKING_STATUS):
            if phase != "commit":
                return preview  # no approval attached: describe only, never change
            if approval.get("approved") is not True or approval.get("proposal_id") != proposal.proposal_id:
                raise ToolError(
                    "APPROVAL_MISMATCH: The approval does not match the current proposal (the booking or the "
                    "request changed). Nothing was changed."
                )

        updated = apply_proposal(booking, proposal)
        store.save(updated)
        logger.info("%s applied for guest %s (approval %s)", action, guest.guest_id, approval.get("approval_id"))
        return StatusChangeResult(
            status="done",
            changed=True,
            message=f"Done: {proposal.summary}",
            proposal=view,
            booking=BookingView(**updated.to_public_dict()),
        )

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Sunrise Hostel MCP server (stdio).")
    parser.add_argument("--config", help="Path to config/agent.toml")
    args = parser.parse_args(argv)
    # stdout carries the MCP protocol; keep logs quiet on stderr unless something goes wrong.
    logging.basicConfig(level=logging.WARNING, format="[mcp-server] %(levelname)s %(message)s")
    settings = load_settings(args.config)
    create_server(settings).run()


if __name__ == "__main__":
    main()
