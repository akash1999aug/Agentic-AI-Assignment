"""Offline test double for Claude: deterministic and rule-based. It is NOT a language model.

It lets the whole agent run without an API key: the loop, the MCP server over stdio, the approval
gate, the step limit, memory and the guest-context checks. It reads the conversation history and
returns a real `anthropic` BetaMessage (text, or one tool_use block), the same shape Claude returns,
so the agent loop runs the exact same code path in both modes.

It only understands the small set of requests the assignment uses (booking questions, check-in and
checkout requests with simple times like "tomorrow at 7 am", room numbers, follow-ups, small talk).
Real conversations should use Claude.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from anthropic.types.beta import BetaMessage

from .bookings import format_date, format_dt

OFFLINE_MODEL_NAME = "offline-test-double"

_NOW_IN_PROMPT = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})")
_ROOM = re.compile(r"\broom\s*(?:no\.?|number|#)?\s*(\d{2,4}[a-z]?)\b", re.IGNORECASE)
_CHECK_OUT = re.compile(r"\bcheck(?:ing)?[\s-]*(?:me\s+)?out\b|\bcheckout\b", re.IGNORECASE)
_CHECK_IN = re.compile(r"\bcheck(?:ing)?[\s-]*(?:me\s+)?in\b|\bcheckin\b", re.IGNORECASE)
_QUESTION = re.compile(
    r"^\s*(?:and\s+)?(?:so\s+)?(when|what|what's|whats|which|where|is|are|do|does|how|show|tell)\b", re.IGNORECASE
)
_POLITE_REQUEST = re.compile(
    r"\bcheck me\b|\bplease\b|\bcan you\b|\bcould you\b|\bi want to\b|\bi'd like to\b|\bi would like to\b", re.IGNORECASE
)
_BOTH_ACTIONS = re.compile(
    r"\bcheck(?:\s+me)?[\s-]*(?:in|out)\s*(?:or|/)\s*(?:check(?:\s+me)?[\s-]*)?(?:in|out)\b|\bcheck[\s-]*in\s*/\s*out\b",
    re.IGNORECASE,
)
_AMBIGUOUS_CHANGE = re.compile(
    r"\b(update|change|modify|sort out)\b.*\b(stay|booking|status|reservation)\b|\bcheck me\b(?!\s*(?:in|out))",
    re.IGNORECASE,
)
_IN_SCOPE = re.compile(
    r"\broom\b|\bbooking\b|\bbooked\b|\breservation\b|\bcheck(?:ing|ed)?[\s-]*(?:me\s+)?(?:in|out)\b|\bcheckout\b"
    r"|\bcheckin\b|\bstay\b|\bstatus\b"
    r"|\bnights?\b|\bmy dates\b|\barriv\w*|\bdepart\w*|\bleav(?:e|ing)\b",
    re.IGNORECASE,
)
_OUT_OF_SCOPE = re.compile(
    r"\b(taxi|cab|uber|restaurants?|food|eat|breakfast|lunch|dinner|weather|forecast|rain|tours?|museums?|airport"
    r"|flights?|trains?|bus|wi-?fi|news|jokes?|recommend\w*|nearby|directions?|shopping|bars?)\b",
    re.IGNORECASE,
)
_GREETING = re.compile(r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|thanks|thank you)\b", re.IGNORECASE)
_FOLLOW_UP = re.compile(r"\bagain\b|\bremind me\b|\bwhat was\b|\byou said\b|^\s*and\b.*\?\s*$", re.IGNORECASE)
_AMPM = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", re.IGNORECASE)
_H24 = re.compile(r"\bat\s+(\d{1,2}):(\d{2})\b")
_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_CODE = re.compile(r"^([A-Z][A-Z_]{2,}):\s*")


@dataclass
class _Call:
    name: str
    arguments: dict[str, Any]
    result: str
    is_error: bool


def _as_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return block
    if hasattr(block, "model_dump"):
        return block.model_dump()
    return {}


def _now_from_prompt(system: str) -> datetime:
    match = _NOW_IN_PROMPT.search(system)
    if match:
        return datetime.fromisoformat(f"{match.group(1)}T{match.group(2)}:{match.group(3)}")
    return datetime.now().replace(second=0, microsecond=0)


def requested_action(text: str) -> str | None:
    """'check_in' / 'check_out' when the guest asks for one; None for questions and unclear requests."""
    if _BOTH_ACTIONS.search(text):
        return None  # "check in or out?" is unclear: ask
    asks = bool(_QUESTION.match(text)) or text.strip().endswith("?")
    if asks and not _POLITE_REQUEST.search(text):
        return None
    wants_out = bool(_CHECK_OUT.search(text))
    wants_in = bool(_CHECK_IN.search(text))
    if wants_out and not wants_in:
        return "check_out"
    if wants_in and not wants_out:
        return "check_in"
    return None


def requested_time(text: str, now: datetime) -> str | None:
    """'tomorrow at 7 am' -> '2026-12-01T07:00'; None means 'now'."""
    lowered = text.lower()
    day: date | None = None
    if "tomorrow" in lowered:
        day = now.date() + timedelta(days=1)
    elif "today" in lowered or "tonight" in lowered:
        day = now.date()
    elif (iso := _ISO_DATE.search(lowered)) is not None:
        try:
            day = date.fromisoformat(iso.group(1))
        except ValueError:
            return iso.group(1)  # not a real date: pass it on so the booking system can explain
    else:
        for index, name in enumerate(_WEEKDAYS):
            if re.search(rf"\b{name}\b", lowered):
                ahead = (index - now.weekday()) % 7 or 7
                day = now.date() + timedelta(days=ahead)
                break

    hour: int | None = None
    minute = 0
    if (m := _AMPM.search(lowered)) is not None:
        hour = int(m.group(1)) % 12
        minute = int(m.group(2) or 0)
        if m.group(3).startswith("p"):
            hour += 12
    elif (m := _H24.search(lowered)) is not None:
        hour, minute = int(m.group(1)), int(m.group(2))

    if hour is None and day is None:
        return None
    if hour is None:
        return day.isoformat()  # date only; the server applies the default time
    if day is None:
        day = now.date() if (hour, minute) > (now.hour, now.minute) else now.date() + timedelta(days=1)
    return f"{day.isoformat()}T{hour:02d}:{minute:02d}"


def _strip_code(text: str) -> tuple[str | None, str]:
    match = _CODE.match(text)
    if not match:
        return None, text
    return match.group(1), text[match.end():]


def _status_words(status: str) -> str:
    return {
        "booked": "booked (you haven't checked in yet)",
        "checked-in": "checked in",
        "checked-out": "checked out",
    }.get(status, status)


def _describe_booking(booking: dict[str, Any], question: str) -> str:
    q = question.lower()
    asks_room = "room" in q
    asks_dates = "date" in q
    asks_out = asks_dates or bool(re.search(r"check[\s-]*out|checkout|leave|depart", q))
    asks_in = asks_dates or bool(re.search(r"check[\s-]*in|checkin|arriv", q))
    # "Am I checked in?", "Have I checked out?", "Am I booked?", "Did I check in?" (but not "which room am I in?")
    asks_status = "status" in q or bool(re.search(r"\bchecked[\s-]*(?:in|out)\b|\bbooked\b|\bdid i check\b", q))
    check_in = format_date(date.fromisoformat(booking["check_in_date"]))
    checkout = format_date(date.fromisoformat(booking["checkout_date"]))
    parts: list[str] = []
    if asks_room:
        parts.append(f"You're in room {booking['room']}.")
    if asks_out:
        if booking.get("checked_out_at"):
            parts.append(f"You checked out on {format_dt(datetime.fromisoformat(booking['checked_out_at']))}.")
        else:
            parts.append(f"Your checkout date is {checkout}.")
    if asks_in:
        parts.append(f"Your check-in date is {check_in}.")
    if asks_status:
        parts.append(f"Your booking status is {_status_words(booking['status'])}.")
    if not parts:
        parts.append(
            f"Here's your booking: room {booking['room']}, check-in {check_in}, checkout {checkout} "
            f"({booking['nights']} nights), status {_status_words(booking['status'])}."
        )
    return " ".join(parts)


def _error_reply(text: str) -> str:
    code, message = _strip_code(text)
    if code == "ACCESS_DENIED":
        return f"Sorry, I can't show that. {message}"
    if code == "BOOKING_NOT_FOUND":
        return "I couldn't find a booking linked to your account, so I can't help with it here. Please contact the front desk."
    if code == "NOT_ALLOWED":
        return f"I can't do that one: {message}"
    if code == "INVALID_TIME":
        return f"{message} Could you give me another time?"
    if code == "NO_SESSION":
        return "I can't see a logged-in booking right now. Please log in again."
    return f"Sorry, something went wrong: {message}"


class OfflineModel:
    """See the module docstring. Stateless: every decision is a function of (system, messages)."""

    offline = True
    name = OFFLINE_MODEL_NAME

    async def create(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> BetaMessage:
        tool_names = {tool["name"] for tool in tools}
        content, stop_reason = self._decide(system, messages, tool_names)
        return BetaMessage.model_validate(
            {
                "id": f"msg_offline_{len(messages):04d}",
                "type": "message",
                "role": "assistant",
                "model": OFFLINE_MODEL_NAME,
                "content": content,
                "stop_reason": stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        )

    # -- decision logic -------------------------------------------------------------------------

    def _decide(
        self, system: str, messages: list[dict[str, Any]], tool_names: set[str]
    ) -> tuple[list[dict[str, Any]], str]:
        now = _now_from_prompt(system)
        start = self._current_request_index(messages)
        request = messages[start]["content"] if start >= 0 else ""
        calls = self._calls_since(messages, start)
        tool_count = sum(
            1 for m in messages if m["role"] == "assistant" for b in m["content"] if _as_dict(b).get("type") == "tool_use"
        )

        def text(reply: str) -> tuple[list[dict[str, Any]], str]:
            return [{"type": "text", "text": reply}], "end_turn"

        def tool(name: str, arguments: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
            if name not in tool_names:
                return text("Sorry, that isn't something I can do from here.")
            block = {"type": "tool_use", "id": f"toolu_offline_{tool_count + 1:03d}", "name": name, "input": arguments}
            return [block], "tool_use"

        action = requested_action(request)
        room = _ROOM.search(request)

        if not calls:  # first decision for this guest request
            if _GREETING.match(request) and not _IN_SCOPE.search(request):
                return text("Hello! I can look up your booking and check you in or out. What would you like to do?")
            if not _IN_SCOPE.search(request) or (action is None and _OUT_OF_SCOPE.search(request)):
                return text(
                    "Sorry, I can only help with your Sunrise Hostel booking: your room, your dates, and "
                    "checking in or out. For anything else, the front desk will be happy to help."
                )
            if action is None and (_AMBIGUOUS_CHANGE.search(request) or _BOTH_ACTIONS.search(request)):
                return text("Happy to help. Do you want to check in or check out?")
            if action is not None:
                return tool("get_booking", {})
            if room is not None:
                return tool("get_booking", {"room_number": room.group(1)})
            if _FOLLOW_UP.search(request):
                remembered = self._last_booking_before(messages, start)
                if remembered is not None:
                    return text(_describe_booking(remembered, request) + " (That's from earlier in our chat.)")
            return tool("get_booking", {})

        last = calls[-1]
        if last.name == "get_booking":
            if last.is_error:
                return text(_error_reply(last.result))
            booking = json.loads(last.result)
            if action is not None and not any(c.name == "update_booking_status" for c in calls):
                arguments: dict[str, Any] = {"action": action}
                when = requested_time(request, now)
                if when is not None:
                    arguments["requested_time"] = when
                return tool("update_booking_status", arguments)
            return text(_describe_booking(booking, request))

        if last.name == "update_booking_status":
            if last.result.startswith("REJECTED_BY_GUEST"):
                return text("No problem, I haven't changed anything. Your booking stays exactly as it was.")
            if last.is_error:
                return text(_error_reply(last.result))
            result = json.loads(last.result)
            if result.get("status") == "done":
                booking = result.get("booking") or {}
                verb = "checked in" if result["proposal"]["action"] == "check_in" else "checked out"
                effective = format_dt(datetime.fromisoformat(result["proposal"]["effective_at"]))
                return text(
                    f"Done! You're {verb} from room {booking.get('room', '')}, effective {effective}. "
                    f"Your booking status is now {_status_words(booking.get('status', ''))}."
                )
            return text("Nothing has been changed yet.")

        return text("Sorry, I'm not sure how to help with that.")

    # -- history helpers ------------------------------------------------------------------------

    @staticmethod
    def _current_request_index(messages: list[dict[str, Any]]) -> int:
        for index in range(len(messages) - 1, -1, -1):
            if messages[index]["role"] == "user" and isinstance(messages[index]["content"], str):
                return index
        return -1

    @staticmethod
    def _calls_since(messages: list[dict[str, Any]], start: int) -> list[_Call]:
        pending: dict[str, tuple[str, dict[str, Any]]] = {}
        calls: list[_Call] = []
        for message in messages[start + 1 :]:
            if message["role"] == "assistant":
                for block in message["content"]:
                    data = _as_dict(block)
                    if data.get("type") == "tool_use":
                        pending[data["id"]] = (data["name"], dict(data.get("input") or {}))
            elif isinstance(message["content"], list):
                for block in message["content"]:
                    data = _as_dict(block)
                    if data.get("type") == "tool_result" and data.get("tool_use_id") in pending:
                        name, arguments = pending.pop(data["tool_use_id"])
                        calls.append(_Call(name, arguments, str(data.get("content", "")), bool(data.get("is_error"))))
        return calls

    def _last_booking_before(self, messages: list[dict[str, Any]], end: int) -> dict[str, Any] | None:
        """The latest booking state seen in the chat: from a lookup, or from a change that was applied."""
        found: dict[str, Any] | None = None
        for call in self._calls_since(messages[:end], -1):
            if call.is_error:
                continue
            try:
                data = json.loads(call.result)
            except json.JSONDecodeError:
                continue  # e.g. "REJECTED_BY_GUEST: ..."
            if call.name == "get_booking":
                found = data
            elif call.name == "update_booking_status" and isinstance(data.get("booking"), dict):
                found = data["booking"]
        return found
