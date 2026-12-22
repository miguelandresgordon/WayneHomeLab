"""Moodboard F4 — repo-wide pre-commit dispatcher and the project's lint gate."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / ".githooks" / "pre-commit"
MB_VENV = REPO / "moodboard" / ".venv" / "bin"

STUB = """#!/usr/bin/env bash
echo "stub check $*" >> "$(dirname "$0")/../../calls.log"
exit "${STUB_EXIT:-0}"
"""


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    base = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    return subprocess.run([*base, *args], capture_output=True, text=True, env=env, check=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q")
    (r / ".githooks").mkdir()
    shutil.copy(HOOK, r / ".githooks" / "pre-commit")
    _git(r, "config", "core.hooksPath", ".githooks")
    (r / "README.md").write_text("x\n")
    _git(r, "add", "-A")
    assert _git(r, "commit", "-q", "-m", "init").returncode == 0
    return r


def _with_moodboard(r: Path) -> None:
    py = r / "moodboard" / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text(STUB)
    py.chmod(0o755)
    (r / "moodboard" / "notes").mkdir()


def test_hook_is_executable_and_strict() -> None:
    assert os.access(HOOK, os.X_OK)
    assert "set -euo pipefail" in HOOK.read_text(encoding="utf-8")


def test_hook_is_a_noop_without_moodboard(repo: Path) -> None:
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", "a.txt")
    assert _git(repo, "commit", "-q", "-m", "a").returncode == 0


def test_hook_skips_check_when_no_notes_or_data_staged(repo: Path) -> None:
    _with_moodboard(repo)
    (repo / "b.txt").write_text("b\n")
    _git(repo, "add", "b.txt")
    env = {**os.environ, "STUB_EXIT": "1"}
    assert _git(repo, "commit", "-q", "-m", "b", env=env).returncode == 0
    assert not (repo / "moodboard" / "calls.log").exists()


def test_hook_blocks_invalid_notes(repo: Path) -> None:
    _with_moodboard(repo)
    (repo / "moodboard" / "notes" / "n-00000000.md").write_text("bad\n")
    _git(repo, "add", "-A")
    env = {**os.environ, "STUB_EXIT": "1"}
    res = _git(repo, "commit", "-q", "-m", "n", env=env)
    assert res.returncode != 0
    assert "check" in (repo / "moodboard" / "calls.log").read_text()
    env["STUB_EXIT"] = "0"
    assert _git(repo, "commit", "-q", "-m", "n", env=env).returncode == 0


def test_makefile_setup_enables_hooks() -> None:
    mk = (REPO / "moodboard" / "Makefile").read_text(encoding="utf-8")
    assert "git config core.hooksPath .githooks" in mk


@pytest.mark.skipif(not (MB_VENV / "ruff").exists(), reason="moodboard/.venv missing (make setup)")
def test_moodboard_code_is_ruff_clean_and_formatted() -> None:
    mb = REPO / "moodboard"
    paths = ["tools", "tests", "scripts"]
    lint = subprocess.run([str(MB_VENV / "ruff"), "check", *paths], cwd=mb, capture_output=True, text=True)
    assert lint.returncode == 0, lint.stdout
    fmt = subprocess.run([str(MB_VENV / "ruff"), "format", "--check", *paths], cwd=mb, capture_output=True, text=True)
    assert fmt.returncode == 0, fmt.stdout
