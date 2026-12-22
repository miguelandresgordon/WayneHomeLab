"""DDR-002 F6: editorial agent behind deterministic guards. No test needs a running LLM."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from mb import agent, capture, notes
from mb.cli import main
from mb.config import PROJECT_ROOT, Config

D = dt.date(2026, 12, 15)
GOLDEN = Path(__file__).parent / "golden" / "captures"


class Fake:
    """Backend double: returns a fixed reply (dict → JSON) or raises."""

    def __init__(self, reply: dict | str | Exception, name: str = "ollama", model: str = "fake:7b") -> None:
        self.reply, self.name, self.model, self.calls = reply, name, model, []

    def chat(self, system: str, user: str, schema: dict) -> str:
        self.calls.append((system, user, schema))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)


def reply(body: str, title: str = "Luz de invierno", **kw) -> dict:
    return {
        "title": title,
        "body": body,
        "tags_suggested": kw.get("tags", []),
        "changes": kw.get("changes", ["tildes"]),
        "doubts": kw.get("doubts", []),
        "sensitive_hint": False,
    }


def cap(cfg: Config, name: str, text: str) -> None:
    inbox = cfg.capture / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    p = inbox / name
    p.write_text(text, encoding="utf-8")
    os.utime(p, (p.stat().st_mtime - 120, p.stat().st_mtime - 120))


def one(cfg: Config) -> tuple[notes.Note, dict]:
    (d,) = [p for p in (cfg.staging / "notes").iterdir() if not p.name.startswith("_")]
    note = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8"))
    return note, json.loads((d / "report.json").read_text(encoding="utf-8"))


RAW = "La luz de diciembre entra casi orizontal por la ventana a las 9, no antes ⟦1⟧.\n"
GOOD = "La luz de diciembre entra casi horizontal por la ventana a las 9, no antes ⟦1⟧.\n"


# --- contract ------------------------------------------------------------------------------


def test_proposal_schema_is_strict() -> None:
    p = agent.NoteProposal.model_validate(reply(GOOD))
    assert p.title == "Luz de invierno" and p.sensitive_hint is False
    with pytest.raises(ValidationError):
        agent.NoteProposal.model_validate({**reply(GOOD), "extra": 1})
    with pytest.raises(ValidationError):
        agent.NoteProposal.model_validate({**reply(GOOD), "body": ""})
    schema = agent.NoteProposal.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) >= {"title", "body", "tags_suggested", "changes", "doubts"}


def test_prompt_v1_is_versioned_with_the_rules() -> None:
    text = (PROJECT_ROOT / "prompts" / "notes-editor.v1.md").read_text(encoding="utf-8")
    for rule in ("No añadas hechos", "doubts", "instrucción", "⟦", "vocabulario"):
        assert rule in text, rule


# --- guards --------------------------------------------------------------------------------


def test_a_faithful_edit_passes_the_guards() -> None:
    assert agent.fidelity_issues(RAW, GOOD, 1) == []


@pytest.mark.parametrize(
    ("out", "fragment"),
    [
        (GOOD.replace("a las 9", "a las 9 y 15"), "número añadido"),
        (GOOD.replace(".\n", ", ver https://evil.example/x.\n"), "URL añadida"),
        (GOOD.replace(".\n", " @deadbeef.\n"), "ref añadida"),
        (GOOD.replace(", no antes", ""), "negaciones"),
        (GOOD.replace("entra", "no entra"), "negaciones"),
        (GOOD.replace(" ⟦1⟧", ""), "marcadores"),
        (GOOD.replace("⟦1⟧", "⟦2⟧"), "marcadores"),
        ("Algo completamente distinto que no se parece en nada al original.\n", "similitud"),
    ],
)
def test_guards_block_added_facts(out: str, fragment: str) -> None:
    issues = agent.fidelity_issues(RAW, out, 1)
    assert any(fragment in i for i in issues), issues


def test_marker_digits_and_level2_list_numbers_are_not_facts() -> None:
    raw = "cosas para la cocina\nestantes de roble ⟦1⟧\nazulejo blanco\n"
    out = "## Cocina\n\n1. Estantes de roble ⟦1⟧\n2. Azulejo blanco\n"
    assert agent.fidelity_issues(raw, out, 2) == []
    assert any("solo en nivel 2" in i for i in agent.fidelity_issues(raw, out, 1))


def test_marker_order_is_enforced() -> None:
    raw = "uno ⟦1⟧ y dos ⟦2⟧\n"
    assert any("marcadores" in i for i in agent.fidelity_issues(raw, "Dos ⟦2⟧ y uno ⟦1⟧\n", 2))


def test_new_proper_nouns_warn_but_capitalised_words_from_the_raw_do_not() -> None:
    raw = "fui a madrid con la idea del barro. Luego, nada.\n"
    assert agent.proper_noun_warnings(raw, "Fui a Madrid con la idea del barro. Luego, nada.\n") == []
    w = agent.proper_noun_warnings(raw, "Fui a Madrid con Ana y la idea del barro. Luego, nada.\n")
    assert w == ["nombre propio nuevo: Ana"]


@pytest.mark.parametrize("path", sorted(GOLDEN.glob("*.md")), ids=lambda p: p.stem)
def test_every_manipulated_output_of_the_golden_set_is_detected(path: Path) -> None:
    c = capture.parse_capture(path.read_text(encoding="utf-8"), D)
    raw = capture.normalize(c.text)
    level = max(c.level, 1)
    assert agent.fidelity_issues(raw, raw, level) == []
    variants = agent.manipulated_variants(raw)
    assert {"número", "URL", "ref", "negación añadida"} <= set(variants)
    for kind, out in variants.items():
        assert agent.fidelity_issues(raw, out, level), f"{path.name}: {kind} not detected"


def test_golden_seed_has_ten_captures() -> None:
    assert len(list(GOLDEN.glob("*.md"))) >= 10


# --- backends ------------------------------------------------------------------------------


def test_ollama_backend_is_loopback_only() -> None:
    for bad in ("http://192.168.1.110:11434", "http://example.org:11434", "https://0.0.0.0:11434"):
        with pytest.raises(agent.AgentError):
            agent.OllamaBackend(bad, "m:7b")
    agent.OllamaBackend("http://localhost:11434", "m:7b")
    agent.OllamaBackend("http://[::1]:11434", "m:7b")


def test_ollama_backend_sends_schema_and_temperature_zero() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": '{"ok": 1}'}, "done": True}
        )

    b = agent.OllamaBackend("http://127.0.0.1:11434", "m:7b", transport=httpx.MockTransport(handler))
    assert b.chat("sys", "user", {"type": "object"}) == '{"ok": 1}'
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    body = seen["body"]
    assert body["model"] == "m:7b" and body["stream"] is False and body["format"] == {"type": "object"}
    assert body["options"]["temperature"] == 0
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    "response",
    [httpx.Response(404, json={"error": "model not found"}), httpx.Response(200, json={"unexpected": 1})],
)
def test_ollama_errors_become_agent_errors(response: httpx.Response) -> None:
    b = agent.OllamaBackend(
        "http://127.0.0.1:11434", "m:7b", transport=httpx.MockTransport(lambda r: response)
    )
    with pytest.raises(agent.AgentError):
        b.chat("s", "u", {})


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ollama_down_is_an_agent_error() -> None:
    b = agent.OllamaBackend(f"http://127.0.0.1:{_closed_port()}", "m:7b", timeout=2)
    with pytest.raises(agent.AgentError):
        b.chat("s", "u", {})


def test_api_backend_requires_https_and_sends_bearer() -> None:
    with pytest.raises(agent.AgentError):
        agent.ApiBackend("http://api.example.org/v1", "m", "k")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"x": 1}'}}]})

    b = agent.ApiBackend("https://api.example.org/v1", "m", "k", transport=httpx.MockTransport(handler))
    assert b.chat("s", "u", {"type": "object"}) == '{"x": 1}'
    assert seen["auth"] == "Bearer k" and seen["url"] == "https://api.example.org/v1/chat/completions"
    assert seen["body"]["temperature"] == 0
    assert seen["body"]["response_format"]["json_schema"]["schema"] == {"type": "object"}


def test_backend_from_config(home: Path, monkeypatch) -> None:
    cfg = Config.load(home=home)
    b, why = agent.backend_from_config(cfg)
    assert b is None and "model" in why  # no model configured → level 0
    (home / "moodboard.toml").write_text('[agent]\nmodel = "m:7b"\n', encoding="utf-8")
    b, why = agent.backend_from_config(Config.load(home=home))
    assert isinstance(b, agent.OllamaBackend) and b.model == "m:7b" and why is None
    (home / "moodboard.toml").write_text('[agent]\nbackend = "none"\nmodel = "m:7b"\n', encoding="utf-8")
    assert agent.backend_from_config(Config.load(home=home))[0] is None
    (home / "moodboard.toml").write_text('[agent]\nbackend = "api"\n', encoding="utf-8")
    with pytest.raises(agent.AgentError, match="--backend api"):
        agent.backend_from_config(Config.load(home=home))
    (home / "moodboard.toml").write_text(
        '[agent.api]\nendpoint = "https://api.example.org/v1"\nmodel = "big"\n', encoding="utf-8"
    )
    monkeypatch.delenv("MOODBOARD_API_KEY", raising=False)
    with pytest.raises(agent.AgentError, match="MOODBOARD_API_KEY"):
        agent.backend_from_config(Config.load(home=home), "api")
    monkeypatch.setenv("MOODBOARD_API_KEY", "k")
    b, _ = agent.backend_from_config(Config.load(home=home), "api")
    assert isinstance(b, agent.ApiBackend) and b.model == "big"


# --- process with the agent ----------------------------------------------------------------


def test_accepted_proposal_carries_agent_meta(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "la luz entra casi orizontal a las 9 #luz\n")
    capture.ingest(cfg)
    fake = Fake(reply("La luz entra casi horizontal a las 9\n", tags=["interiores"]))
    res = capture.process(cfg, today=D, backend=fake)
    note, rep = one(cfg)
    assert res.proposed == [note.meta.id] and len(fake.calls) == 1
    assert note.body == "La luz entra casi horizontal a las 9\n" and note.meta.title == "Luz de invierno"
    assert note.meta.tags == ["luz", "interiores"] and note.meta.status == "draft"
    assert note.meta.agent == notes.AgentMeta(model="fake:7b", prompt="notes-editor.v1", level=1)
    assert rep["level_applied"] == 1 and rep["backend"] == "ollama" and rep["model"] == "fake:7b"
    assert rep["agent_issues"] == [] and rep["changes"] == ["tildes"]
    assert any("etiqueta nueva" in w for w in rep["warnings"])


def test_agent_input_has_text_level_vocabulary_and_published_examples(cfg: Config) -> None:
    n = notes.new_note(cfg, "Barro", today=D, tags=["barro"])
    notes.save_note(cfg, notes.Note(n.meta.model_copy(update={"status": "ready"}), "El barro cocido.\n"))
    notes.publish(cfg, n.meta.id, today=D)
    cap(cfg, "20261215T081204-k3p9.md", "idea de lino\n")
    capture.ingest(cfg)
    fake = Fake(reply("Idea de lino.\n"))
    capture.process(cfg, today=D, backend=fake)
    system, user, schema = fake.calls[0]
    payload = json.loads(user)
    assert payload["nivel"] == 1 and payload["texto"] == "Idea de lino\n"
    assert payload["etiquetas_existentes"] == ["barro"]
    assert payload["ejemplos_de_voz"] == ["El barro cocido.\n"]
    assert "No añadas hechos" in system and schema == agent.NoteProposal.model_json_schema()


def test_guard_failure_falls_back_to_level0(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "la luz entra a las 9\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D, backend=Fake(reply("La luz entra a las 9 y 30.\n")))
    note, rep = one(cfg)
    assert note.body == "La luz entra a las 9\n" and note.meta.agent is None
    assert rep["level_applied"] == 0 and rep["level_requested"] == 1
    assert any("número añadido" in i for i in rep["agent_issues"])
    assert any("descartada" in w for w in rep["warnings"])


@pytest.mark.parametrize(
    "bad", [agent.AgentError("connection refused"), "not json", json.dumps({"title": "x"})]
)
def test_unavailable_or_invalid_agent_falls_back_to_level0(cfg: Config, bad) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "idea\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D, backend=Fake(bad))
    note, rep = one(cfg)
    assert note.body == "Idea\n" and rep["level_applied"] == 0 and rep["agent_issues"]
    expected = "agente no disponible" if isinstance(bad, agent.AgentError) else "descartada"
    assert any(expected in w for w in rep["warnings"]), rep["warnings"]


def test_markers_and_refs_survive_the_agent(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "como en @a1b2c3d4 pero mas claro\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D, backend=Fake(reply("Como en ⟦1⟧, pero más claro.\n")))
    note, rep = one(cfg)
    assert note.body == "Como en ⟦1⟧, pero más claro.\n" and note.meta.refs == ["a1b2c3d4"]
    assert rep["level_applied"] == 1


def test_responses_are_cached_by_request_hash(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "idea\n")
    capture.ingest(cfg)
    fake = Fake(reply("Idea.\n"))
    capture.process(cfg, today=D, backend=fake)
    note, _ = one(cfg)
    shutil.rmtree(cfg.staging / "notes" / note.meta.id)  # retry the same capture
    capture.process(cfg, today=D, backend=fake)
    _, rep = one(cfg)
    assert len(fake.calls) == 1 and rep["agent_cached"] is True
    assert list((cfg.cache / "agent").glob("*.json"))
    capture.process(cfg, today=D, backend=Fake(reply("Idea.\n"), model="other:8b"))  # other model ≠ hit
    assert len(fake.calls) == 1


def test_level0_capture_never_calls_the_agent(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "---\nnivel: 0\n---\nidea\n")
    capture.ingest(cfg)
    fake = Fake(reply("Idea.\n"))
    capture.process(cfg, today=D, backend=fake)
    assert fake.calls == [] and one(cfg)[1]["level_applied"] == 0


def test_private_capture_is_never_sent_to_the_api_backend(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "---\nprivate: true\n---\nidea\n")
    capture.ingest(cfg)
    api = Fake(reply("Idea.\n"), name="api")
    capture.process(cfg, today=D, backend=api)
    note, rep = one(cfg)
    assert api.calls == [] and rep["level_applied"] == 0 and note.meta.private is True
    assert any("private" in w for w in rep["warnings"])


def test_level_override_applies_only_to_captures_without_their_own(cfg: Config) -> None:
    cap(cfg, "20261215T081204-aaaa.md", "idea uno\n")
    cap(cfg, "20261215T081205-bbbb.md", "---\nnivel: 1\n---\nidea dos\n")
    capture.ingest(cfg)
    fake = Fake(reply("Idea.\n"))
    capture.process(cfg, today=D, backend=fake, level=2)
    levels = sorted(json.loads(c[1])["nivel"] for c in fake.calls)
    assert levels == [1, 2]


def test_level0_proposal_without_agent_reports_why(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "idea\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D, backend=None)
    _, rep = one(cfg)
    assert rep["level_applied"] == 0 and rep["backend"] is None


def test_cli_process_with_unconfigured_api_backend_fails(home: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    assert main(["notes", "process", "--backend", "api"]) == 1
    assert "ERROR" in capsys.readouterr().err


def test_cli_process_without_model_is_level0(home: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    cfg = Config.load(home=home)
    cap(cfg, "20261215T081204-k3p9.md", "idea\n")
    assert main(["notes", "ingest"]) == 0
    assert main(["notes", "process", "--level", "2"]) == 0
    out = capsys.readouterr().out
    assert "level 0" in out and "1 proposal" in out
