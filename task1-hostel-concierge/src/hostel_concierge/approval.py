"""Human approval: who decides, and how the decision travels to the MCP server.

Which tools need approval is decided by config ([approval] require_approval), not by the prompt.
The agent loop (agent.py) pauses on those tools and calls an Approver; the decision is then sent
to the MCP server in the request `_meta`, bound to the exact proposal the guest saw.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Protocol

import anyio
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text

from .context import APPROVAL_META_KEY, GuestContext

PREVIEW_META: dict[str, Any] = {APPROVAL_META_KEY: {"phase": "preview"}}


@dataclass(frozen=True)
class ApprovalDecision:
    approved: bool
    approval_id: str
    decided_at: str
    channel: str  # "console" or "scripted"

    def commit_meta(self, proposal_id: str) -> dict[str, Any]:
        return {
            APPROVAL_META_KEY: {
                "phase": "commit",
                "approved": self.approved,
                "proposal_id": proposal_id,
                "approval_id": self.approval_id,
                "decided_at": self.decided_at,
                "decided_by": "guest",
            }
        }


def make_decision(approved: bool, channel: str) -> ApprovalDecision:
    return ApprovalDecision(
        approved=approved,
        approval_id=uuid.uuid4().hex[:12],
        decided_at=datetime.now().isoformat(timespec="seconds"),
        channel=channel,
    )


class Approver(Protocol):
    async def ask(self, proposal: dict[str, Any], guest: GuestContext) -> ApprovalDecision: ...


def render_proposal(proposal: dict[str, Any]) -> Panel:
    body = Text()
    body.append(f"{proposal.get('summary', '')}\n", style="bold")
    for note in proposal.get("notes", []):
        body.append(f"  - {note}\n")
    body.append(f"\nProposal id: {proposal.get('proposal_id', '?')}", style="dim")
    return Panel(
        body,
        title="Approval needed before anything changes",
        subtitle=escape("config: [approval] require_approval"),
        border_style="yellow",
    )


_YES = {"y", "yes", "approve"}
_NO = {"n", "no", "reject"}


class ConsoleApprover:
    """Asks the guest in the terminal. Only y / yes / approve approves; n / no / reject rejects.

    Anything else is asked again (three tries). Ctrl+C, end of input or no clear answer counts as reject.
    """

    def __init__(self, console: Console) -> None:
        self.console = console

    async def ask(self, proposal: dict[str, Any], guest: GuestContext) -> ApprovalDecision:
        self.console.print(render_proposal(proposal))
        for _ in range(3):
            self.console.print("[bold yellow]Approve this action?[/] \\[y = approve / n = reject]: ", end="")
            try:
                answer = await anyio.to_thread.run_sync(input)
            except (EOFError, KeyboardInterrupt):
                self.console.print("\n[yellow]No answer, so this counts as rejected.[/]")
                return make_decision(False, "console")
            answer = answer.strip().lower()
            if answer in _YES:
                return make_decision(True, "console")
            if answer in _NO:
                return make_decision(False, "console")
            self.console.print("Please type y to approve or n to reject.")
        self.console.print("[yellow]No clear answer, so this counts as rejected.[/]")
        return make_decision(False, "console")


class ScriptedApprover:
    """Pre-recorded decisions, for the reference run and the tests. Runs out -> reject."""

    def __init__(self, decisions: Iterable[bool | str] = (), console: Console | None = None) -> None:
        self._queue: deque[bool] = deque(self._to_bool(d) for d in decisions)
        self.console = console
        self.asked: list[dict[str, Any]] = []

    @staticmethod
    def _to_bool(value: bool | str) -> bool:
        if isinstance(value, bool):
            return value
        return value.strip().lower() in _YES

    async def ask(self, proposal: dict[str, Any], guest: GuestContext) -> ApprovalDecision:
        self.asked.append(proposal)
        approved = self._queue.popleft() if self._queue else False
        if self.console is not None:
            self.console.print(render_proposal(proposal))
            verdict = "[green]y (approve)[/]" if approved else "[red]n (reject)[/]"
            self.console.print(f"[bold yellow]Approve this action?[/] -> scripted answer: {verdict}")
        return make_decision(approved, "scripted")
