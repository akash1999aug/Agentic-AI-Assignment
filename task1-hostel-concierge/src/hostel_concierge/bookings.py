"""Bookings: the mock data store and the business rules for check-in / checkout.

These rules live on the MCP server side, so they hold no matter what the model asks for.
The model can propose an action; only an action that fits the booking ever reaches the guest
for approval, and only an approved one is applied.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Literal, get_args

Status = Literal["booked", "checked-in", "checked-out"]
Action = Literal["check_in", "check_out"]
STATUSES: tuple[str, ...] = get_args(Status)
ACTIONS: tuple[str, ...] = get_args(Action)

DEFAULT_CHECK_IN_TIME = time(14, 0)
DEFAULT_CHECKOUT_TIME = time(11, 0)
PAST_TOLERANCE = timedelta(minutes=5)


class DomainError(Exception):
    """A request that does not fit the booking. `code` is stable; `message` is guest-readable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def format_date(value: date) -> str:
    return f"{value:%a} {value.day} {value:%b %Y}"


def format_dt(value: datetime) -> str:
    return f"{format_date(value.date())}, {value:%H:%M}"


@dataclass(frozen=True)
class Booking:
    guest_id: str
    name: str
    room: str
    check_in_date: date
    checkout_date: date
    status: Status
    checked_in_at: datetime | None = None
    checked_out_at: datetime | None = None

    @property
    def nights(self) -> int:
        return (self.checkout_date - self.check_in_date).days

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Booking:
        status = str(record["status"])
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r} for guest {record.get('guest_id')}")
        check_in = date.fromisoformat(str(record["check_in_date"]))
        checkout = date.fromisoformat(str(record["checkout_date"]))
        if checkout <= check_in:
            raise ValueError(f"checkout must be after check-in for guest {record.get('guest_id')}")
        return cls(
            guest_id=str(record["guest_id"]),
            name=str(record["name"]),
            room=str(record["room"]),
            check_in_date=check_in,
            checkout_date=checkout,
            status=status,  # type: ignore[arg-type]
        )

    def to_public_dict(self) -> dict[str, Any]:
        """What the guest may see about their own booking (no internal ids)."""
        return {
            "guest_name": self.name,
            "room": self.room,
            "check_in_date": self.check_in_date.isoformat(),
            "checkout_date": self.checkout_date.isoformat(),
            "nights": self.nights,
            "status": self.status,
            "checked_in_at": self.checked_in_at.isoformat(timespec="minutes") if self.checked_in_at else None,
            "checked_out_at": self.checked_out_at.isoformat(timespec="minutes") if self.checked_out_at else None,
        }


class BookingStore:
    """In-memory store loaded from the mock JSON file. Changes last for the server process (one chat session)."""

    def __init__(self, bookings: Iterable[Booking]) -> None:
        self._by_guest: dict[str, Booking] = {b.guest_id: b for b in bookings}

    @classmethod
    def from_json_file(cls, path: str | Path) -> BookingStore:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(Booking.from_record(rec) for rec in data["guests"])

    def get(self, guest_id: str) -> Booking | None:
        return self._by_guest.get(guest_id)

    def save(self, booking: Booking) -> None:
        self._by_guest[booking.guest_id] = booking

    def all(self) -> list[Booking]:
        return list(self._by_guest.values())


def is_immediate_request(requested: str | None, now: datetime) -> bool:
    """True for "now" requests (no time given, "now", or today's date without a time).

    Such a proposal is bound to "now", not to a minute, so a guest who approves a few seconds later,
    after the minute has rolled over, still approves exactly what they saw.
    """
    text = (requested or "").strip().lower()
    if not text or text == "now":
        return True
    if len(text) == 10:
        try:
            return date.fromisoformat(text) == now.date()
        except ValueError:
            return False
    return False


def resolve_requested_time(action: str, requested: str | None, now: datetime) -> datetime:
    """Turn the tool's `requested_time` (ISO 8601, or empty for "now") into a concrete time."""
    text = (requested or "").strip()
    if not text or text.lower() == "now":
        return now
    try:
        if len(text) == 10:  # a date without a time, e.g. 2026-12-01
            day = date.fromisoformat(text)
            if day == now.date():
                return now
            default = DEFAULT_CHECK_IN_TIME if action == "check_in" else DEFAULT_CHECKOUT_TIME
            when = datetime.combine(day, default)
        else:
            when = datetime.fromisoformat(text)
    except ValueError:
        raise DomainError(
            "INVALID_TIME",
            f"'{text}' is not a date and time I understand. Use ISO 8601, for example 2026-12-01T07:00.",
        ) from None
    if when.tzinfo is not None:  # mock system: everything is hostel local time
        when = when.replace(tzinfo=None)
    when = when.replace(second=0, microsecond=0)
    if when < now - PAST_TOLERANCE:
        raise DomainError("INVALID_TIME", f"{format_dt(when)} is in the past (it is now {format_dt(now)}).")
    return when


def check_transition(booking: Booking, action: str, when: datetime) -> None:
    """Raise DomainError when the action does not fit the booking. Returns None when it is allowed."""
    if action not in ACTIONS:
        raise DomainError("INVALID_REQUEST", f"Unknown action '{action}'. Use 'check_in' or 'check_out'.")

    if action == "check_in":
        if booking.status == "checked-in":
            since = f" since {format_dt(booking.checked_in_at)}" if booking.checked_in_at else ""
            raise DomainError("NOT_ALLOWED", f"You are already checked in to room {booking.room}{since}.")
        if booking.status == "checked-out":
            raise DomainError(
                "NOT_ALLOWED",
                "This booking has already been checked out, so it can't be checked in again. "
                "Please speak to the front desk about a new booking.",
            )
        if when.date() < booking.check_in_date:
            raise DomainError(
                "NOT_ALLOWED",
                f"Your booking starts on {format_date(booking.check_in_date)}, so check-in is possible "
                f"from that day, not on {format_date(when.date())}.",
            )
        if when.date() >= booking.checkout_date:
            raise DomainError(
                "NOT_ALLOWED",
                f"Your booking ends on {format_date(booking.checkout_date)}, so check-in on "
                f"{format_date(when.date())} isn't possible.",
            )
        return

    # check_out
    if booking.status == "booked":
        raise DomainError(
            "NOT_ALLOWED",
            f"You haven't checked in yet (your booking starts on {format_date(booking.check_in_date)}), "
            "so there is nothing to check out of. If your plans have changed, please contact the front desk.",
        )
    if booking.status == "checked-out":
        when_out = format_dt(booking.checked_out_at) if booking.checked_out_at else format_date(booking.checkout_date)
        raise DomainError("NOT_ALLOWED", f"You have already checked out ({when_out}).")
    if when.date() > booking.checkout_date:
        raise DomainError(
            "NOT_ALLOWED",
            f"Your booking ends on {format_date(booking.checkout_date)}. Checking out later than that "
            "would extend your stay, which the front desk has to arrange.",
        )
    if booking.checked_in_at and when < booking.checked_in_at:
        raise DomainError("NOT_ALLOWED", "The checkout time can't be before your check-in time.")


@dataclass(frozen=True)
class Proposal:
    """Exactly what would change. Shown to the guest for approval; its id binds the approval to it."""

    proposal_id: str
    action: Action
    guest_id: str
    guest_name: str
    room: str
    effective_at: datetime
    from_status: Status
    to_status: Status
    summary: str
    notes: tuple[str, ...]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "action": self.action,
            "guest_name": self.guest_name,
            "room": self.room,
            "effective_at": self.effective_at.isoformat(timespec="minutes"),
            "from_status": self.from_status,
            "to_status": self.to_status,
            "summary": self.summary,
            "notes": list(self.notes),
        }


def build_proposal(booking: Booking, action: str, when: datetime, *, immediate: bool = False) -> Proposal:
    """Describe an allowed action. Call check_transition first."""
    to_status: Status = "checked-in" if action == "check_in" else "checked-out"
    verb = "Check in" if action == "check_in" else "Check out"
    if immediate:
        summary = f"{verb} {booking.name} (room {booking.room}) now ({format_dt(when)})."
    else:
        summary = f"{verb} {booking.name} (room {booking.room}) on {format_dt(when)}."
    notes: list[str] = []
    if action == "check_out":
        days_early = (booking.checkout_date - when.date()).days
        if days_early > 0:
            plural = "s" if days_early != 1 else ""
            notes.append(
                f"This is {days_early} day{plural} earlier than the booked checkout date "
                f"({format_date(booking.checkout_date)})."
            )
        else:
            notes.append("This matches the booked checkout date.")
    else:
        notes.append(f"The stay runs until {format_date(booking.checkout_date)} ({booking.nights} nights booked).")
    notes.append(f"Booking status changes from '{booking.status}' to '{to_status}'.")
    timing = "now" if immediate else when.isoformat()
    fingerprint = f"{booking.guest_id}|{booking.room}|{action}|{timing}|{booking.status}"
    proposal_id = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:12]
    return Proposal(
        proposal_id=proposal_id,
        action=action,  # type: ignore[arg-type]
        guest_id=booking.guest_id,
        guest_name=booking.name,
        room=booking.room,
        effective_at=when,
        from_status=booking.status,
        to_status=to_status,
        summary=summary,
        notes=tuple(notes),
    )


def apply_proposal(booking: Booking, proposal: Proposal) -> Booking:
    if proposal.action == "check_in":
        return replace(booking, status=proposal.to_status, checked_in_at=proposal.effective_at)
    return replace(booking, status=proposal.to_status, checked_out_at=proposal.effective_at)
