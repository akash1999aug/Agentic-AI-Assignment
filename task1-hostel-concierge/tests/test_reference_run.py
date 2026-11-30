"""The reference runner: it checks its input, and never saves a file of nothing but errors."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from hostel_concierge import reference_run

from .conftest import PROJECT_DIR, ScriptedModel


def run_main(*argv: str) -> int:
    with pytest.raises(SystemExit) as exit_info:
        reference_run.main(list(argv))
    return exit_info.value.code


@pytest.mark.parametrize("only", ["refrence", ",", "reference,nope"])
def test_unknown_scenario_names_are_refused(tmp_path, only) -> None:
    out = tmp_path / "out"
    assert run_main("--offline", "--quiet", "--only", only, "--out", str(out)) == 2
    assert not out.exists()


def test_nothing_is_saved_when_every_turn_fails(tmp_path, monkeypatch) -> None:
    """For example a run with no API key: the old traces stay as they were."""
    monkeypatch.setattr(reference_run, "make_model", lambda *a, **k: ScriptedModel([RuntimeError("no key")] * 3))
    out = tmp_path / "out"
    assert run_main("--quiet", "--only", "ask-when-unclear,booking-not-found", "--out", str(out)) == 1
    assert not out.exists()


def test_selected_scenarios_are_saved(tmp_path) -> None:
    out = tmp_path / "out"
    assert run_main("--offline", "--quiet", "--only", "ask-when-unclear", "--out", str(out)) == 0
    saved = (out / "reference_run.md").read_text(encoding="utf-8")
    assert "Offline test double" in saved and "check in or check out" in saved
    assert (out / "reference_run.jsonl").read_text(encoding="utf-8").strip()
    for name in ("reference_run.md", "reference_run.jsonl"):
        assert b"\r" not in (out / name).read_bytes(), f"{name} should use LF line endings on every OS"


def test_output_to_the_null_device(tmp_path) -> None:
    """On Windows the null device (> NUL) claims to be a terminal, but it is not a console.

    Its output must still be switched to UTF-8, or the box-drawing divider lines crash the run.
    This runs in a child process without PYTHONIOENCODING, because that variable hides the problem.
    """
    out = tmp_path / "out"
    hidden = {"PYTHONIOENCODING", "PYTHONUTF8", "ANTHROPIC_API_KEY"}
    proc = subprocess.run(
        [sys.executable, "-c", "from hostel_concierge.reference_run import main; main()"]
        + ["--offline", "--only", "ask-when-unclear", "--out", str(out)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=PROJECT_DIR,
        env={key: value for key, value in os.environ.items() if key not in hidden},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert (out / "reference_run.md").is_file()
