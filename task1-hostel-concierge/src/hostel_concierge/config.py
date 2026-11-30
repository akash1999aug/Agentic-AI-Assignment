"""Configuration: one TOML file shared by the agent host and the MCP server.

`config/agent.toml` decides, among other things, which tools pause for human approval and how
many tool iterations one guest request may use. Both processes load the same file, so the
approval policy is a single source of truth that is enforced on both sides of the MCP boundary.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_PROJECT_DIR = PACKAGE_DIR.parent.parent  # <project>/src/hostel_concierge -> <project>
CONFIG_ENV_VAR = "HOSTEL_CONFIG"


@dataclass(frozen=True)
class AgentSettings:
    model: str
    effort: str
    max_tokens: int
    max_tool_iterations: int
    show_thinking: bool
    refusal_fallback: bool
    tool_timeout_seconds: float


@dataclass(frozen=True)
class ApprovalPolicy:
    """Which tools must pause for a human decision before they may change anything."""

    require_approval: frozenset[str]

    def requires_approval(self, tool_name: str) -> bool:
        return tool_name in self.require_approval


@dataclass(frozen=True)
class Clock:
    """Hostel local time. A fixed value keeps demos and traces reproducible."""

    fixed_now: datetime | None = None

    def now(self) -> datetime:
        if self.fixed_now is not None:
            return self.fixed_now
        return datetime.now().replace(second=0, microsecond=0)


@dataclass(frozen=True)
class Settings:
    config_path: Path
    project_dir: Path
    agent: AgentSettings
    approval: ApprovalPolicy
    clock: Clock
    bookings_file: Path


class ConfigError(Exception):
    """The configuration file is missing or invalid."""


def default_config_path() -> Path:
    """--config flag > $HOSTEL_CONFIG > ./config/agent.toml > the copy next to this package."""
    env_value = os.environ.get(CONFIG_ENV_VAR)
    if env_value:
        return Path(env_value)
    cwd_candidate = Path.cwd() / "config" / "agent.toml"
    if cwd_candidate.is_file():
        return cwd_candidate
    return DEFAULT_PROJECT_DIR / "config" / "agent.toml"


def load_settings(path: str | Path | None = None) -> Settings:
    config_path = Path(path) if path else default_config_path()
    config_path = config_path.resolve()
    if not config_path.is_file():
        raise ConfigError(f"Config file not found: {config_path}")
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {config_path}: {exc}") from exc

    project_dir = config_path.parent.parent
    agent_raw = raw.get("agent", {})
    approval_raw = raw.get("approval", {})
    clock_raw = raw.get("clock", {})
    data_raw = raw.get("data", {})

    try:
        agent = AgentSettings(
            model=os.environ.get("ANTHROPIC_MODEL") or str(agent_raw.get("model", "claude-opus-5-5")),
            effort=str(agent_raw.get("effort", "medium")),
            max_tokens=int(agent_raw.get("max_tokens", 16000)),
            max_tool_iterations=int(agent_raw.get("max_tool_iterations", 5)),
            show_thinking=bool(agent_raw.get("show_thinking", True)),
            refusal_fallback=bool(agent_raw.get("refusal_fallback", True)),
            tool_timeout_seconds=float(agent_raw.get("tool_timeout_seconds", 20)),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Invalid [agent] value in {config_path}: {exc}") from exc
    if agent.max_tool_iterations < 0:
        raise ConfigError("[agent] max_tool_iterations must be 0 or more")

    require = approval_raw.get("require_approval", [])
    if not isinstance(require, list) or not all(isinstance(x, str) for x in require):
        raise ConfigError("[approval] require_approval must be a list of tool names")

    now_text = str(clock_raw.get("now", "") or "").strip()
    try:
        fixed_now = datetime.fromisoformat(now_text) if now_text else None
    except ValueError as exc:
        raise ConfigError(f"[clock] now is not an ISO date-time: {now_text!r}") from exc
    if fixed_now is not None and fixed_now.tzinfo is not None:
        fixed_now = fixed_now.replace(tzinfo=None)

    bookings_file = Path(str(data_raw.get("bookings_file", "data/bookings.json")))
    if not bookings_file.is_absolute():
        bookings_file = (project_dir / bookings_file).resolve()

    return Settings(
        config_path=config_path,
        project_dir=project_dir,
        agent=agent,
        approval=ApprovalPolicy(frozenset(require)),
        clock=Clock(fixed_now),
        bookings_file=bookings_file,
    )


def _is_console(stream: Any) -> bool:
    try:
        if not stream.isatty():
            return False
        # On Windows the null device (> NUL) also claims to be a TTY, but it has no console size.
        os.get_terminal_size(stream.fileno())
    except (OSError, ValueError, AttributeError):
        return False
    return True


def use_utf8_output() -> None:
    """When output is redirected or piped on Windows, Python defaults to the ANSI code page and the
    trace's box-drawing characters would crash it. Consoles are fine already, so only redirected
    streams are switched to UTF-8."""
    import sys

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and not _is_console(stream):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def load_dotenv(path: Path) -> None:
    """Minimal .env support (KEY=VALUE lines). Never overrides variables that are already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value
