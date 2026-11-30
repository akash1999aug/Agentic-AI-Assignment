"""Trace of what the agent did: printed live in the terminal and saved as Markdown / JSONL."""

from __future__ import annotations

import json
import time
from typing import Any

from rich.console import Console
from rich.markup import escape

from .context import GUEST_CONTEXT_META_KEY, GuestContext


def _btype(block: Any) -> str | None:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


def _battr(block: Any, name: str) -> Any:
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)


def _short(value: Any, limit: int = 220) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


class TraceRecorder:
    def __init__(self, console: Console | None = None, *, live: bool = True) -> None:
        self.console = console
        self.live = live and console is not None
        self.events: list[dict[str, Any]] = []
        self._t0 = time.perf_counter()

    # -- recording --------------------------------------------------------------------------------

    def _add(self, kind: str, **data: Any) -> None:
        event = {"t": round(time.perf_counter() - self._t0, 3), "kind": kind, **data}
        self.events.append(event)
        if self.live:
            self._render(event)

    def session_start(
        self,
        *,
        label: str,
        guest: GuestContext,
        model: str,
        offline: bool,
        max_tool_iterations: int,
        approval_tools: list[str],
        tools: list[str],
    ) -> None:
        self._add(
            "session_start",
            label=label,
            guest={"guest_id": guest.guest_id, "room": guest.room, "name": guest.name},
            model=model,
            offline=offline,
            max_tool_iterations=max_tool_iterations,
            approval_tools=approval_tools,
            tools=tools,
        )

    def user(self, text: str) -> None:
        self._add("user", text=text)

    def model_response(self, *, call_no: int, response: Any) -> None:
        content = list(response.content)
        thinking = [t for b in content if _btype(b) == "thinking" and (t := _battr(b, "thinking"))]
        texts = [t for b in content if _btype(b) == "text" and (t := _battr(b, "text"))]
        tool_uses = [{"name": _battr(b, "name"), "input": _battr(b, "input")} for b in content if _btype(b) == "tool_use"]
        other = [_btype(b) for b in content if _btype(b) not in {"thinking", "text", "tool_use"}]
        usage = getattr(response, "usage", None)
        self._add(
            "model_response",
            call=call_no,
            model=getattr(response, "model", "?"),
            stop_reason=getattr(response, "stop_reason", None),
            thinking=thinking,
            text=texts,
            tool_uses=tool_uses,
            other_blocks=other,
            usage={
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
                "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", None),
            },
        )

    def tool_call(self, *, iteration: int, name: str, arguments: dict[str, Any], read_only: bool, needs_approval: bool) -> None:
        self._add(
            "tool_call", iteration=iteration, name=name, arguments=arguments, read_only=read_only, needs_approval=needs_approval
        )

    def args_dropped(self, *, name: str, dropped: list[str]) -> None:
        self._add("args_dropped", name=name, dropped=dropped)

    def context_attached(self, *, guest: GuestContext) -> None:
        self._add("context_attached", meta_key=GUEST_CONTEXT_META_KEY, guest_id=guest.guest_id, room=guest.room)

    def guard(self, *, name: str, reason: str) -> None:
        self._add("guard", name=name, reason=reason)

    def tool_result(self, *, name: str, phase: str, outcome: Any) -> None:
        self._add(
            "tool_result",
            name=name,
            phase=phase,
            is_error=outcome.is_error,
            error_code=outcome.error_code,
            text=outcome.text,
            structured=outcome.structured,
        )

    def approval_requested(self, *, name: str, proposal: dict[str, Any]) -> None:
        self._add("approval_requested", name=name, proposal=proposal)

    def approval_decision(self, *, decision: Any) -> None:
        self._add(
            "approval_decision",
            approved=decision.approved,
            approval_id=decision.approval_id,
            channel=decision.channel,
        )

    def step_limit(self, *, limit: int, pending: list[str]) -> None:
        self._add("step_limit", limit=limit, pending=pending)

    def assistant_reply(self, *, text: str, outcome: str, tool_iterations: int, model_calls: int) -> None:
        self._add("assistant_reply", text=text, outcome=outcome, tool_iterations=tool_iterations, model_calls=model_calls)

    def error(self, *, where: str, message: str, detail: str = "") -> None:
        self._add("error", where=where, message=message, detail=detail)

    # -- live rendering ---------------------------------------------------------------------------

    def _render(self, e: dict[str, Any]) -> None:
        c = self.console
        assert c is not None
        kind = e["kind"]
        if kind == "model_response":
            usage = e["usage"]
            tokens = ""
            if usage.get("input_tokens"):
                tokens = f" (in {usage['input_tokens']} / out {usage['output_tokens']} tokens)"
            c.print(f"[dim]  \\[model call {e['call']}] {escape(str(e['model']))} -> stop_reason={e['stop_reason']}{tokens}[/]")
            for thought in e["thinking"]:
                c.print(f"[dim italic]     thinking: {escape(_short(thought, 300))}[/]")
        elif kind == "tool_call":
            tag = "read-only" if e["read_only"] else ("needs approval" if e["needs_approval"] else "changes state")
            c.print(f"[cyan]  \\[step {e['iteration']}] tool {e['name']} {escape(_short(e['arguments']))}  ({tag})[/]")
        elif kind == "context_attached":
            c.print(
                f"[dim]           + _meta {e['meta_key']} = {{guest_id: {e['guest_id']}, room: {e['room']}}}"
                "  (from the login session, not from the model)[/]"
            )
        elif kind == "args_dropped":
            c.print(
                f"[yellow]           ! dropped argument(s) not in the tool schema: {', '.join(e['dropped'])}"
                " (identity only comes from the session)[/]"
            )
        elif kind == "guard":
            c.print(f"[red]           ! blocked by the host: {escape(_short(e['reason']))}[/]")
        elif kind == "tool_result":
            if e["is_error"]:
                c.print(f"[red]           <- {escape(_short(e['text']))}[/]")
            elif e["phase"] == "preview":
                summary = (e["structured"] or {}).get("proposal", {}).get("summary", "")
                c.print(f"[green]           <- preview only, nothing changed: {escape(summary)}[/]")
            else:
                c.print(f"[green]           <- ok: {escape(_short(e['structured'] or e['text']))}[/]")
        elif kind == "approval_requested":
            c.print(
                f"[bold yellow]  || loop paused: {e['name']} needs the guest's approval "
                "(config \\[approval] require_approval)[/]"
            )
        elif kind == "approval_decision":
            if e["approved"]:
                c.print(f"[bold green]  || guest APPROVED (approval id {e['approval_id']}) -> committing[/]")
            else:
                c.print("[bold yellow]  || guest REJECTED -> nothing will change[/]")
        elif kind == "step_limit":
            c.print(
                f"[bold red]  \\[STOP] step limit reached: {e['limit']} of {e['limit']} tool iterations used; "
                f"the model still wanted: {', '.join(e['pending'])}[/]"
            )
        elif kind == "error":
            c.print(f"[red]  ! {e['where']} error: {escape(e['message'])}[/]")

    # -- export -----------------------------------------------------------------------------------

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(e, ensure_ascii=False, default=str) for e in self.events) + "\n"

    def to_markdown(self) -> str:
        out: list[str] = []
        for e in self.events:
            kind = e["kind"]
            if kind == "session_start":
                g = e["guest"]
                mode = "offline test double (not an LLM)" if e["offline"] else e["model"]
                out += [
                    f"## Session: {e['label']}",
                    "",
                    f"- Logged-in guest (from the app session): **{g['name'] or 'unknown'}**, "
                    f"guest id `{g['guest_id']}`, room `{g['room']}`",
                    f"- Model: `{mode}`",
                    f"- MCP tools: {', '.join(f'`{t}`' for t in e['tools'])}",
                    f"- Tools that pause for approval (config): {', '.join(f'`{t}`' for t in e['approval_tools']) or 'none'}",
                    f"- Step limit: {e['max_tool_iterations']} tool iteration(s) per request",
                    "",
                ]
            elif kind == "user":
                out += [f"### Guest: \"{e['text']}\"", "", "Trace:", ""]
            elif kind == "model_response":
                line = f"- model call {e['call']}: `stop_reason={e['stop_reason']}`"
                if e["tool_uses"]:
                    line += " -> wants " + ", ".join(f"`{t['name']}`" for t in e["tool_uses"])
                out.append(line)
                for thought in e["thinking"]:
                    out.append(f"  - thinking (summary): _{_short(thought, 300)}_")
            elif kind == "tool_call":
                tag = "read-only" if e["read_only"] else ("needs approval" if e["needs_approval"] else "changes state")
                out.append(f"- step {e['iteration']}: tool **`{e['name']}`** `{_short(e['arguments'])}` ({tag})")
            elif kind == "context_attached":
                out.append(
                    f"  - guest context attached in MCP `_meta` (`{e['meta_key']}`): guest_id=`{e['guest_id']}`, "
                    f"room=`{e['room']}` (from the session, not from the model)"
                )
            elif kind == "args_dropped":
                out.append(f"  - host dropped argument(s) not in the tool schema: `{', '.join(e['dropped'])}`")
            elif kind == "guard":
                out.append(f"  - blocked by the host: {e['reason']}")
            elif kind == "tool_result":
                if e["is_error"]:
                    message = e["text"].removeprefix(f"{e['error_code']}:").strip()
                    out.append(f"  - result ({e['phase']}): **{e['error_code']}**: {_short(message, 400)}")
                elif e["phase"] == "preview":
                    proposal = (e["structured"] or {}).get("proposal", {})
                    out.append(f"  - result (preview, nothing changed): {proposal.get('summary', '')}")
                else:
                    out.append(f"  - result ({e['phase']}): `{_short(e['structured'] or e['text'], 400)}`")
            elif kind == "approval_requested":
                p = e["proposal"]
                out.append(f"- **loop paused for guest approval** (config): {p.get('summary', '')}")
                for note in p.get("notes", []):
                    out.append(f"  - {note}")
            elif kind == "approval_decision":
                verdict = "APPROVED" if e["approved"] else "REJECTED"
                out.append(f"- guest decision: **{verdict}** ({e['channel']}, approval id `{e['approval_id']}`)")
            elif kind == "step_limit":
                out.append(
                    f"- **STEP LIMIT REACHED**: {e['limit']} of {e['limit']} tool iteration(s) used; "
                    f"not executed: {', '.join(e['pending'])}"
                )
            elif kind == "error":
                out.append(f"- **error** ({e['where']}): {e['message']}")
            elif kind == "assistant_reply":
                out += [
                    "",
                    f"**Concierge:** {e['text']}",
                    "",
                    f"_outcome: {e['outcome']} | tool iterations: {e['tool_iterations']} | model calls: {e['model_calls']}_",
                    "",
                ]
        return "\n".join(out) + "\n"
