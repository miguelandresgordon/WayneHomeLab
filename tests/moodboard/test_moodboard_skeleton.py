"""Moodboard (DDR-001/002) — skeleton: repo integration and serving hardening (static checks)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
MB = REPO / "moodboard"


def _compose() -> dict:
    return yaml.safe_load((MB / "docker-compose.yml").read_text(encoding="utf-8"))


def _svc(name: str) -> dict:
    return _compose()["services"][name]


@pytest.mark.parametrize("name", ["web", "preview"])
def test_nginx_image_pinned_unprivileged_and_hardened(name: str) -> None:
    s = _svc(name)
    assert re.fullmatch(r"nginxinc/nginx-unprivileged:\d+\.\d+-alpine", s["image"]), s["image"]
    assert s["read_only"] is True
    assert s["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in s["security_opt"]
    limits = s["deploy"]["resources"]["limits"]
    assert limits["memory"] and limits["cpus"]
    assert any(t.startswith("/tmp") for t in s["tmpfs"]), "unprivileged nginx writes pid/temp to /tmp"


def test_web_binds_loopback_by_default_and_serves_public_read_only() -> None:
    s = _svc("web")
    assert s["ports"] == ["${MOODBOARD_BIND:-127.0.0.1}:${MOODBOARD_PORT:-8080}:8080"]
    vols = s["volumes"]
    assert "./public:/usr/share/nginx/html:ro" in vols
    assert "./nginx.conf:/etc/nginx/conf.d/default.conf:ro" in vols


def test_preview_is_profile_only_and_always_loopback() -> None:
    s = _svc("preview")
    assert s["profiles"] == ["preview"]
    assert s["ports"] == ["127.0.0.1:8081:8080"]
    assert "./preview:/usr/share/nginx/html:ro" in s["volumes"]


def test_nginx_conf_caching_and_gzip() -> None:
    conf = (MB / "nginx.conf").read_text(encoding="utf-8")
    assert re.search(r"listen\s+8080;", conf)
    gzip_types = re.search(r"^\s*gzip_types\s+([^;]*);", conf, re.M).group(1).split()
    assert "text/html" not in gzip_types, "text/html is always gzipped; listing it warns on start"
    assert {"application/json", "text/css", "application/javascript"} <= set(gzip_types)
    assert re.search(r"location /img/\s*\{[^}]*immutable", conf)
    assert re.search(r"location /manifest/\s*\{[^}]*no-cache", conf)


def test_env_example_documents_bind() -> None:
    env = (MB / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^MOODBOARD_BIND=127\.0\.0\.1$", env, re.M)


@pytest.mark.parametrize(
    ("path", "ignored"),
    [
        ("moodboard/originals/2026/12/a.jpg", True),
        ("moodboard/trash/a.jpg", True),
        ("moodboard/inbox/a.heic", True),
        ("moodboard/inbox/.gitkeep", False),
        ("moodboard/public/index.html", True),
        ("moodboard/preview/index.html", True),
        ("moodboard/.cache/agent/x.json", True),
        ("moodboard/.venv/bin/python", True),
        ("moodboard/.env", True),
        ("moodboard/capture/inbox/20261215T081204-k3p9.md", True),
        ("moodboard/staging/notes/n-3f9a1c07/proposal.md", True),
        ("moodboard/data/items.json", False),
        ("moodboard/notes/n-3f9a1c07.md", False),
    ],
)
def test_gitignore_keeps_private_and_generated_out_of_git(path: str, ignored: bool) -> None:
    res = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=REPO, check=False)
    assert (res.returncode == 0) is ignored, path


def test_python_project_uses_uv_lock_and_pinned_interpreter() -> None:
    assert (MB / "pyproject.toml").is_file()
    assert (MB / "uv.lock").is_file(), "reproducible venv: uv sync --locked"
    assert (MB / ".python-version").read_text(encoding="utf-8").strip().startswith("3.13")
    mk = (MB / "Makefile").read_text(encoding="utf-8")
    assert "uv sync --locked" in mk
    assert "pip install" not in mk


def test_run_all_runs_moodboard_suite() -> None:
    text = (REPO / "tests" / "run_all.sh").read_text(encoding="utf-8")
    assert "run_moodboard" in text
    assert "moodboard/.venv/bin/python" in text


def test_ddrs_imported_and_renumbered() -> None:
    d1 = (REPO / "docs" / "ddr" / "DDR-001-moodboard-infinito.md").read_text(encoding="utf-8")
    d2 = (REPO / "docs" / "ddr" / "DDR-002-moodboard-notas-ingesta-movil.md").read_text(encoding="utf-8")
    assert "DDR-004" in d1 and "DDR-002 compara" not in d1, "grid comparison moved to DDR-004"
    assert "MacBook Pro" not in d1 + d2, "dev machine is the MacBook Air M3 (the Pro is corporate)"
    assert "```mermaid" in d1, "text-exported diagrams converted to mermaid"
    assert "Ajustes de implementación" in d2


def test_runbook_and_agents_reference_moodboard() -> None:
    assert (REPO / "docs" / "moodboard.md").is_file()
    assert "moodboard/" in (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "docs/moodboard.md" in (REPO / "README.md").read_text(encoding="utf-8")
