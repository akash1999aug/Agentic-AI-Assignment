"""Guest context: who is logged in, decided by the app, never by the model.

The app creates a GuestContext when the guest logs in. On every MCP tool call the agent host
attaches it to the request's `_meta` field (not to the tool arguments). The model only ever
produces a tool name and arguments, so it has no way to set or change these values, and nothing
the guest types in the chat can reach `_meta` either.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

# Keys inside the MCP request `_meta` object ("prefix/name" form, as the MCP spec suggests).
GUEST_CONTEXT_META_KEY = "sunrise/guest_context"
APPROVAL_META_KEY = "sunrise/approval"


@dataclass(frozen=True)
class GuestContext:
    guest_id: str
    room: str
    name: str = ""

    @property
    def first_name(self) -> str:
        return self.name.split()[0] if self.name.strip() else "there"

    def to_meta(self) -> dict[str, Any]:
        return {GUEST_CONTEXT_META_KEY: asdict(self)}

    @classmethod
    def from_meta(cls, meta: Mapping[str, Any] | None) -> GuestContext | None:
        raw = (meta or {}).get(GUEST_CONTEXT_META_KEY)
        if not isinstance(raw, Mapping):
            return None
        guest_id = str(raw.get("guest_id") or "").strip()
        room = normalize_room(str(raw.get("room") or ""))
        if not guest_id or not room:
            return None
        return cls(guest_id=guest_id, room=room, name=str(raw.get("name") or ""))


def normalize_room(value: str) -> str:
    """'Room 305', ' 305 ', '#305' -> '305'."""
    text = value.strip().lower().removeprefix("room").strip().lstrip("#").strip()
    return text.upper()
