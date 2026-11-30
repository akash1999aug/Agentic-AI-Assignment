"""End to end: the real CLI, the real MCP server subprocess over stdio, the offline test double.

The guest's keystrokes (including the y / n approval answer) are piped into stdin.
"""

from __future__ import annotations

import os
import subprocess
import sys

from .conftest import PROJECT_DIR


def run_cli(*args: str, stdin: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "200", "NO_COLOR": "1"}
    env.pop("ANTHROPIC_API_KEY", None)
    return subprocess.run(
        [sys.executable, "-m", "hostel_concierge", "--offline", *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=PROJECT_DIR,
        env=env,
        timeout=120,
    )


def test_reference_prompts_through_the_real_cli() -> None:
    stdin = "\n".join(
        [
            "When is my checkout, and which room am I in?",
            "Check me out tomorrow at 7 am.",
            "y",
            "Show me the booking for room 204.",
            "What's the weather today?",
            "And what is my room again?",
            "/quit",
        ]
    )
    proc = run_cli(stdin=stdin)
    out = proc.stdout
    assert proc.returncode == 0, proc.stderr
    assert "You're in room 305. Your checkout date is Thu 3 Dec 2026." in out  # R1
    assert "Approval needed before anything changes" in out  # R2 pauses
    assert "guest APPROVED" in out and "You're checked out from room 305" in out
    assert "ACCESS_DENIED" in out and "can't show that" in out  # R3 blocked by context
    assert "I can only help with your Sunrise Hostel booking" in out  # R4 declined
    assert "(That's from earlier in our chat.)" in out  # memory


def test_step_limit_through_the_real_cli() -> None:
    proc = run_cli("--max-steps", "1", stdin="Check me out tomorrow at 7 am.\n/quit\n")
    assert proc.returncode == 0, proc.stderr
    assert "step limit reached" in proc.stdout
    assert "I had to stop" in proc.stdout
    assert "Approval needed" not in proc.stdout  # stopped before the risky action


def test_odd_piped_input_does_not_crash_the_cli() -> None:
    """A byte-order mark (PowerShell pipes) and text that looks like rich markup are shown as typed."""
    proc = run_cli(stdin="\ufeff/whoami\n[/x] hello [bold]\n/history\n/quit\n")
    assert proc.returncode == 0, proc.stderr
    assert "Logged in as Aarav Mehta (guest id G-1001, room 305)." in proc.stdout
    assert "1. [/x] hello [bold]" in proc.stdout
    assert "I can only help with your Sunrise Hostel booking" in proc.stdout
    assert "Traceback" not in proc.stdout + proc.stderr


def test_rejection_and_errors_through_the_real_cli() -> None:
    rejected = run_cli(stdin="Check me out tomorrow at 7 am.\nn\n/quit\n")
    assert "guest REJECTED" in rejected.stdout and "haven't changed anything" in rejected.stdout

    not_arrived = run_cli("--guest", "G-1003", stdin="Please check me out now.\n/quit\n")
    assert "haven't checked in yet" in not_arrived.stdout
    assert "Approval needed" not in not_arrived.stdout

    no_booking = run_cli("--guest", "G-1999", "--room", "501", stdin="When is my checkout?\n/quit\n")
    assert no_booking.returncode == 0
    assert "couldn't find a booking" in no_booking.stdout
