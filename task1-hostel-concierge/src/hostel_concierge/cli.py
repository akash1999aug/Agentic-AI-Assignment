"""Terminal chat for the Sunrise Hostel concierge.

    hostel-concierge                      # log in as G-1001 (room 305) and chat with Claude
    hostel-concierge --max-steps 1        # demonstrate the step limit
    hostel-concierge --offline            # no API key: deterministic test double instead of Claude
    hostel-concierge --guest G-1003       # a guest who hasn't arrived yet
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import anyio
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text

from .approval import ConsoleApprover
from .config import ConfigError, default_config_path, load_dotenv, load_settings, use_utf8_output
from .session import DEFAULT_GUEST_ID, LoginError, login, make_model, open_session
from .tracing import TraceRecorder

OUTCOME_STYLE = {
    "answered": "cyan",
    "step_limit": "red",
    "refused": "yellow",
    "truncated": "yellow",
    "error": "red",
}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="hostel-concierge", description="Chat with the Sunrise Hostel concierge as a logged-in guest."
    )
    parser.add_argument("--guest", default=DEFAULT_GUEST_ID, help="guest id to log in as (default: G-1001, room 305)")
    parser.add_argument("--room", help="room for a simulated account with no booking (use with an unknown --guest)")
    parser.add_argument("--name", help="display name for a simulated account")
    parser.add_argument(
        "--offline", action="store_true", help="use the deterministic offline test double instead of Claude (no key)"
    )
    parser.add_argument("--max-steps", type=int, help="override [agent] max_tool_iterations (the step limit)")
    parser.add_argument("--model", help="override the Claude model id from the config")
    parser.add_argument("--config", help="path to config/agent.toml")
    parser.add_argument("--no-trace", action="store_true", help="hide the live agent trace")
    parser.add_argument("--save-trace", metavar="PATH", help="save the session trace as Markdown (+ a .jsonl twin)")
    return parser.parse_args(argv)


async def chat(args: argparse.Namespace, console: Console) -> int:
    config_path = Path(args.config) if args.config else default_config_path()
    load_dotenv(config_path.resolve().parent.parent / ".env")  # before the settings, which read ANTHROPIC_MODEL
    try:
        settings = load_settings(config_path)
    except ConfigError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        return 2
    if args.max_steps is not None and args.max_steps < 0:
        console.print("[red]--max-steps must be 0 or more[/]")
        return 2
    try:
        guest = login(settings, args.guest, room=args.room, name=args.name)
    except LoginError as exc:
        console.print(f"[red]Login failed:[/] {escape(str(exc))}")
        return 2

    if not args.offline and not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        console.print(
            "[yellow]No ANTHROPIC_API_KEY is set. Unless you are logged in with `ant auth login`, calls to Claude "
            "will fail. Use --offline to try the app without a key.[/]"
        )

    model = make_model(settings, offline=args.offline, model_name=args.model)
    tracer = TraceRecorder(console, live=not args.no_trace)
    echo_input = not sys.stdin.isatty()  # show piped input, so a scripted transcript reads naturally
    exit_code = 0
    try:
        async with open_session(
            settings,
            guest,
            model=model,
            approver=ConsoleApprover(console),
            tracer=tracer,
            max_tool_iterations=args.max_steps,
            label=f"interactive chat as {guest.guest_id}",
        ) as agent:
            mode = "OFFLINE TEST DOUBLE (rule-based, not an LLM)" if model.offline else f"Claude ({model.name})"
            console.print(
                Panel(
                    f"Logged in as [bold]{guest.name}[/] (guest id {guest.guest_id}, room {guest.room})\n"
                    f"Model: {mode}\n"
                    f"MCP tools: {', '.join(agent.toolbox.tool_names)}\n"
                    f"Needs approval (config): {', '.join(sorted(settings.approval.require_approval)) or 'none'}\n"
                    f"Step limit: {agent.max_tool_iterations} tool iteration(s) per request\n"
                    "Commands: /whoami  /history  /quit",
                    title="Sunrise Hostel concierge",
                    border_style="blue",
                )
            )
            if agent.unguarded_tools:
                console.print(
                    f"[bold yellow]Warning: {', '.join(agent.unguarded_tools)} can change bookings but is not in "
                    "config \\[approval] require_approval, so it will run without asking.[/]"
                )
            while True:
                console.print("\n[bold]You:[/] ", end="")
                try:
                    line = await anyio.to_thread.run_sync(input)
                except (EOFError, KeyboardInterrupt):
                    console.print()
                    break
                text = line.lstrip("\ufeff").strip()  # PowerShell pipes can start with a byte-order mark
                if echo_input:
                    console.print(text, markup=False)
                if not text:
                    continue
                command = text.lower()
                if command in {"/quit", "/exit", "quit", "exit"}:
                    break
                if command == "/whoami":
                    console.print(f"Logged in as {guest.name} (guest id {guest.guest_id}, room {guest.room}).", markup=False)
                    continue
                if command == "/history":
                    said = agent.memory.guest_messages()
                    console.print(f"{len(agent.memory)} messages in this session's memory. You said:")
                    for number, message in enumerate(said, 1):
                        console.print(f"  {number}. {message}", markup=False)
                    continue
                result = await agent.run_turn(text)
                console.print(
                    Panel(Text(result.text), title="Concierge", border_style=OUTCOME_STYLE.get(result.outcome, "cyan"))
                )
    except Exception as exc:  # noqa: BLE001 - e.g. the MCP server failed to start
        console.print(f"[red]The concierge could not run: {type(exc).__name__}: {escape(str(exc))}[/]")
        exit_code = 1
    finally:
        if args.save_trace:
            path = Path(args.save_trace)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(tracer.to_markdown(), encoding="utf-8", newline="\n")  # same bytes on every OS
            path.with_suffix(".jsonl").write_text(tracer.to_jsonl(), encoding="utf-8", newline="\n")
            console.print(f"[dim]Trace saved to {path}[/]")
    console.print("Goodbye!")
    return exit_code


def main(argv: list[str] | None = None) -> None:
    use_utf8_output()
    console = Console()
    args = parse_args(argv)
    try:
        code = anyio.run(chat, args, console)
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)
