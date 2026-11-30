from __future__ import annotations

import json
from datetime import datetime

import pytest

from hostel_concierge.bookings import (
    BookingStore,
    DomainError,
    apply_proposal,
    build_proposal,
    check_transition,
    resolve_requested_time,
)

NOW = datetime(2026, 11, 30, 10, 0)


def test_mock_data_matches_the_assignment(settings) -> None:
    data = json.loads(settings.bookings_file.read_text(encoding="utf-8"))
    guests = data["guests"]
    assert 4 <= len(guests) <= 6
    statuses = {g["status"] for g in guests}
    assert {"booked", "checked-in", "checked-out"} <= statuses
    by_room = {g["room"]: g for g in guests}
    assert by_room["305"]["status"] == "checked-in"  # the reference guest
    assert "204" in by_room  # the room R3 asks about belongs to someone else


def test_requested_time_defaults_to_now_and_parses_iso() -> None:
    assert resolve_requested_time("check_out", None, NOW) == NOW
    assert resolve_requested_time("check_out", "now", NOW) == NOW
    assert resolve_requested_time("check_out", "2026-12-01T07:00", NOW) == datetime(2026, 12, 1, 7, 0)
    assert resolve_requested_time("check_out", "2026-12-01", NOW) == datetime(2026, 12, 1, 11, 0)
    assert resolve_requested_time("check_in", "2026-12-02", NOW) == datetime(2026, 12, 2, 14, 0)


@pytest.mark.parametrize("value", ["yesterday please", "2026-13-40T07:00", "2026-11-29T09:00"])
def test_requested_time_rejects_bad_or_past_values(value: str) -> None:
    with pytest.raises(DomainError) as info:
        resolve_requested_time("check_out", value, NOW)
    assert info.value.code == "INVALID_TIME"


@pytest.mark.parametrize(
    ("guest_id", "action", "when", "error_code"),
    [
        ("G-1001", "check_out", datetime(2026, 12, 1, 7, 0), None),  # checked-in, early checkout: fine
        ("G-1001", "check_out", datetime(2026, 12, 3, 10, 0), None),  # on the booked date: fine
        ("G-1001", "check_out", datetime(2026, 12, 4, 10, 0), "NOT_ALLOWED"),  # after the booking ends
        ("G-1001", "check_in", NOW, "NOT_ALLOWED"),  # already checked in
        ("G-1003", "check_out", NOW, "NOT_ALLOWED"),  # not arrived yet
        ("G-1003", "check_in", NOW, "NOT_ALLOWED"),  # booking starts 2 Dec
        ("G-1003", "check_in", datetime(2026, 12, 2, 15, 0), None),
        ("G-1004", "check_out", NOW, "NOT_ALLOWED"),  # already checked out
        ("G-1004", "check_in", NOW, "NOT_ALLOWED"),
        ("G-1005", "check_in", NOW, None),  # arrives today
        ("G-1001", "teleport", NOW, "INVALID_REQUEST"),
    ],
)
def test_transition_rules(store: BookingStore, guest_id, action, when, error_code) -> None:
    booking = store.get(guest_id)
    assert booking is not None
    if error_code is None:
        check_transition(booking, action, when)
    else:
        with pytest.raises(DomainError) as info:
            check_transition(booking, action, when)
        assert info.value.code == error_code
        assert info.value.message  # always a guest-readable explanation


def test_not_arrived_checkout_message_is_clear(store: BookingStore) -> None:
    with pytest.raises(DomainError) as info:
        check_transition(store.get("G-1003"), "check_out", NOW)
    assert "haven't checked in yet" in info.value.message


def test_proposal_is_stable_and_applies(store: BookingStore) -> None:
    booking = store.get("G-1001")
    when = datetime(2026, 12, 1, 7, 0)
    first = build_proposal(booking, "check_out", when)
    second = build_proposal(booking, "check_out", when)
    assert first.proposal_id == second.proposal_id
    assert build_proposal(booking, "check_out", datetime(2026, 12, 1, 8, 0)).proposal_id != first.proposal_id
    assert "Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00." == first.summary
    assert any("2 days earlier" in note for note in first.notes)
    updated = apply_proposal(booking, first)
    assert updated.status == "checked-out"
    assert updated.checked_out_at == when
    assert booking.status == "checked-in"  # the original is untouched (immutable)
