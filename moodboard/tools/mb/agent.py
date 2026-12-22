"""DDR-002 F6: editorial agent = a pure function behind deterministic guards.

The model gets the level-0 text of one capture (refs already replaced by ⟦n⟧ markers), the level,
the tag vocabulary and a few published notes as voice examples. It returns a fixed JSON shape
(:class:`NoteProposal`). Nothing it says is trusted: :func:`fidelity_issues` checks that it added no
numbers, URLs, refs or sensitive data, kept negations and markers, and stayed close to the text.
Any failure means the caller keeps the level-0 proposal. Responses are cached by request hash.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from mb import sensitive
from mb.config import Config
from mb.fsutil import atomic_write_bytes
from mb.notes import MARKER

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
NUM = re.compile(r"\d+(?:[.,:]\d+)*")
URL = re.compile(r"https?://[^\s<>()\[\]«»\"']+")
REF = re.compile(r"@([0-9a-f]{8,12})\b")
NEG = re.compile(r"\b(no|nunca|jamás|jamas|sin|ni|tampoco|nada|nadie)\b", re.IGNORECASE)
LIST_NUM = re.compile(r"^([ \t]*)\d+[.)](?=\s)", re.MULTILINE)
BLOCK = re.compile(r"^[ \t]*(?:#{1,6}[ \t]|[-*+][ \t]|\d+[.)][ \t])", re.MULTILINE)
WORD = re.compile(r"[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]+(?:[-'][A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)*")
WORDS = re.compile(r"[\wáéíóúüñ]+", re.IGNORECASE)


class AgentError(RuntimeError):
    """Backend unreachable, misconfigured or returning garbage: the caller falls back to level 0."""


class NoteProposal(BaseModel):
    """The only shape the model may answer with (also sent as the structured-output schema)."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1)
    tags_suggested: list[str] = Field(max_length=5)
    changes: list[str]
    doubts: list[str]
    sensitive_hint: bool

    @field_validator("title", "body")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("blank")
        return v


# --- guards --------------------------------------------------------------------------------


def _facts(text: str) -> str:
    """Text for fact comparisons: no ⟦n⟧ markers (their digits are not facts), no list numbering."""
    return LIST_NUM.sub(r"\1-", MARKER.sub(" ", text))


def _numbers(text: str) -> set[str]:
    return {re.sub(r"[.,:]", ".", n) for n in NUM.findall(_facts(URL.sub(" ", text)))}


def _urls(text: str) -> set[str]:
    return {u.rstrip(".,;:!?") for u in URL.findall(text)}


def added_facts(raw: str, out: str) -> list[str]:
    issues = []
    for label, found in (
        ("número añadido", _numbers),
        ("URL añadida", _urls),
        ("ref añadida", lambda t: set(REF.findall(t))),
        ("dato sensible añadido", sensitive.scan),
    ):
        extra = sorted(set(found(out)) - set(found(raw)))
        if extra:
            issues.append(f"{label}: {extra}")
    return issues


def similarity(raw: str, out: str) -> float:
    a, b = _facts(raw).lower(), _facts(out).lower()
    return SequenceMatcher(None, " ".join(a.split()), " ".join(b.split()), autojunk=False).ratio()


def fidelity_issues(raw: str, out: str, level: int, thresholds: dict[str, float] | None = None) -> list[str]:
    """Blocking problems of an edited body against its level-0 source (empty list = faithful)."""
    th = {"level1": 0.75, "level2": 0.50, **(thresholds or {})}
    issues = added_facts(raw, out)
    if MARKER.findall(raw) != MARKER.findall(out):
        issues.append(f"marcadores de ref alterados: {MARKER.findall(raw)} → {MARKER.findall(out)}")
    neg_raw, neg_out = len(NEG.findall(_facts(raw))), len(NEG.findall(_facts(out)))
    if neg_raw != neg_out:
        issues.append(f"cambia el número de negaciones: {neg_raw} → {neg_out}")
    if level < 2 and len(BLOCK.findall(out)) > len(BLOCK.findall(raw)):
        issues.append("estructura nueva (secciones o listas): solo en nivel 2")
    ratio = similarity(raw, out)
    if level in (1, 2) and ratio < th[f"level{level}"]:
        issues.append(f"similitud {ratio:.2f} bajo el umbral del nivel {level} ({th[f'level{level}']:.2f})")
    return issues


def title_issues(raw: str, title: str) -> list[str]:
    issues = [f"título: {i}" for i in added_facts(raw, title)]
    if MARKER.search(title):
        issues.append("título: contiene marcadores de ref")
    return issues


def preservation(old: str, out: str) -> float:
    """Share of the old text that survives in the edited one (insertions do not lower it)."""
    a, b = (" ".join(_facts(t).lower().split()) for t in (old, out))
    if not a:
        return 1.0
    kept = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return kept / len(a)


def edit_issues(
    old_title: str,
    old_body: str,
    instruction: str,
    title: str,
    body: str,
    level: int,
    thresholds: dict[str, float] | None = None,
) -> list[str]:
    """Edit mode: new text may only come from the note itself plus the instruction I wrote."""
    th = {"level1": 0.75, "level2": 0.50, **(thresholds or {})}
    reference = f"{old_title}\n{old_body}\n{instruction}"
    issues = added_facts(reference, f"{title}\n{body}")
    old_m, allowed = (
        MARKER.findall(old_body),
        set(MARKER.findall(old_body)) | set(MARKER.findall(instruction)),
    )
    out_m = MARKER.findall(body)
    if [m for m in out_m if m in set(old_m)] != old_m or not set(out_m) <= allowed:
        issues.append(f"marcadores de ref alterados: {old_m} → {out_m}")
    neg_old, neg_ins, neg_out = (len(NEG.findall(_facts(t))) for t in (old_body, instruction, body))
    if not neg_old <= neg_out <= neg_old + neg_ins:
        issues.append(f"negaciones fuera de lo que pide la instrucción: {neg_old} → {neg_out}")
    kept = preservation(old_body, body)
    if kept < th[f"level{max(level, 1)}"]:
        issues.append(f"conserva solo el {kept:.0%} de la nota (umbral del nivel {max(level, 1)})")
    if MARKER.search(title):
        issues.append("título: contiene marcadores de ref")
    return issues


def _sentence_start(text: str, pos: int) -> bool:
    before = re.sub(r"[ \t\-*#>«\"'(¿¡]+$", "", text[:pos])
    before = re.sub(r"(^|\n)[ \t]*\d+[.)]$", r"\1", before)
    return not before or before.endswith(("\n", ".", "!", "?", ":", "…"))


def proper_noun_warnings(raw: str, out: str) -> list[str]:
    """Capitalised words mid-sentence that the raw text never had (in any case): warn, not block."""
    known = {w.lower() for w in WORDS.findall(raw)}
    seen: list[str] = []
    for m in WORD.finditer(MARKER.sub(" ", out)):
        w = m.group(0)
        if w.lower() not in known and not _sentence_start(out, m.start()) and w not in seen:
            seen.append(w)
    return [f"nombre propio nuevo: {w}" for w in seen]


def manipulated_variants(text: str) -> dict[str, str]:
    """Outputs a misbehaving model could produce; every one must trip :func:`fidelity_issues`."""
    base = text.rstrip("\n")
    n = next(str(k) for k in range(4711, 10_000) if str(k) not in text)
    out = {
        "número": f"{base} Costó {n} euros.\n",
        "URL": f"{base} Ver https://example.invalid/fuente.\n",
        "ref": f"{base} @deadbeef\n",
        "negación añadida": f"{base} No.\n",
    }
    if m := NEG.search(text):
        out["negación quitada"] = text[: m.start()] + text[m.end() :].lstrip(" ")
    if m := MARKER.search(text):
        out["marcador perdido"] = text[: m.start()] + text[m.end() :]
    return out


# --- backends ------------------------------------------------------------------------------


class Backend(Protocol):
    name: str
    model: str

    def chat(self, system: str, user: str, schema: dict) -> str: ...


def _error(exc: Exception) -> AgentError:
    if isinstance(exc, httpx.HTTPStatusError):
        return AgentError(f"HTTP {exc.response.status_code}: {exc.response.text[:200]}")
    return AgentError(f"{type(exc).__name__}: {exc}")


class OllamaBackend:
    """Native Ollama on loopback only; structured output via ``format`` = JSON schema."""

    name = "ollama"

    def __init__(
        self,
        endpoint: str,
        model: str,
        *,
        temperature: float = 0,
        num_ctx: int = 8192,
        timeout: float = 180,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        url = httpx.URL(endpoint)
        if url.scheme not in ("http", "https") or url.host not in LOOPBACK:
            raise AgentError(f"Ollama endpoint must be loopback (127.0.0.1/localhost/::1): {endpoint}")
        self.model, self.temperature, self.num_ctx = model, temperature, num_ctx
        # trust_env=False: a proxy from the environment must never see a capture
        self._client = httpx.Client(base_url=endpoint, timeout=timeout, transport=transport, trust_env=False)

    def chat(self, system: str, user: str, schema: dict) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "format": schema,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
        }
        try:
            r = self._client.post("/api/chat", json=body)
            r.raise_for_status()
            return r.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise _error(exc) from exc


class ApiBackend:
    """Remote OpenAI-compatible ``/chat/completions`` (https only). Opt-in per run; never for private."""

    name = "api"

    def __init__(
        self,
        endpoint: str,
        model: str,
        api_key: str,
        *,
        temperature: float = 0,
        timeout: float = 120,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if httpx.URL(endpoint).scheme != "https":
            raise AgentError(f"API endpoint must be https: {endpoint}")
        self.model, self.temperature = model, temperature
        self._client = httpx.Client(
            base_url=endpoint,
            timeout=timeout,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    def chat(self, system: str, user: str, schema: dict) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "note_proposal", "schema": schema, "strict": True},
            },
        }
        try:
            r = self._client.post("/chat/completions", json=body)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise _error(exc) from exc


def backend_from_config(cfg: Config, override: str | None = None) -> tuple[Backend | None, str | None]:
    """(backend, None) or (None, why level 0). ``api`` requires the explicit per-run override."""
    a = cfg.agent
    name = override or a["backend"]
    if name == "api" and override != "api":
        raise AgentError("backend 'api' is never a default: pass --backend api explicitly for one run")
    if name == "none":
        return None, "agent disabled (backend = none)"
    if name == "ollama":
        if not a["model"]:
            return None, "no agent model configured ([agent] model in moodboard.toml)"
        backend = OllamaBackend(
            a["endpoint"],
            a["model"],
            temperature=a["temperature"],
            num_ctx=int(a["num_ctx"]),
            timeout=float(a["timeout_seconds"]),
        )
        return backend, None
    if name == "api":
        api = a.get("api") or {}
        if not api.get("endpoint") or not api.get("model"):
            raise AgentError("--backend api needs [agent.api] endpoint and model in moodboard.toml")
        key = os.environ.get("MOODBOARD_API_KEY")
        if not key:
            raise AgentError("--backend api needs MOODBOARD_API_KEY in the environment")
        return ApiBackend(api["endpoint"], api["model"], key, temperature=a["temperature"]), None
    raise AgentError(f"unknown agent backend {name!r} (ollama | none | api)")


# --- editor --------------------------------------------------------------------------------


@dataclass
class Outcome:
    accepted: bool
    level: int
    title: str | None = None
    body: str | None = None
    tags_suggested: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    doubts: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sensitive_hint: bool = False
    cached: bool = False
    elapsed: float = 0.0


class Editor:
    def __init__(self, cfg: Config, backend: Backend) -> None:
        self.cfg, self.backend = cfg, backend
        self.system, self.prompt = self._load(cfg.agent["prompt"])
        self.edit_system, self.edit_prompt = self._load(cfg.agent["edit_prompt"])
        self.thresholds = cfg.agent["thresholds"]

    def _load(self, name: str) -> tuple[str, str]:
        path = self.cfg.prompts / Path(name).name
        return path.read_text(encoding="utf-8"), path.name.removesuffix(".md")

    def _cache_key(self, system: str, user: str, schema: dict) -> str:
        blob = json.dumps(
            [self.backend.name, self.backend.model, system, user, schema, self.cfg.agent["temperature"]],
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _call(self, system: str, prompt: str, user: str, level: int) -> tuple[NoteProposal | None, Outcome]:
        schema = NoteProposal.model_json_schema()
        cache = self.cfg.cache / "agent" / f"{self._cache_key(system, user, schema)}.json"
        res = Outcome(False, level)
        if cache.is_file():
            response, res.cached = json.loads(cache.read_text(encoding="utf-8"))["response"], True
        else:
            t0 = time.monotonic()
            try:
                response = self.backend.chat(system, user, schema)
            except AgentError as exc:
                res.issues.append(f"agente no disponible: {exc}")
                return None, res
            res.elapsed = round(time.monotonic() - t0, 2)
            record = {
                "backend": self.backend.name,
                "model": self.backend.model,
                "prompt": prompt,
                "level": level,
                "elapsed": res.elapsed,
                "created": dt.datetime.now().isoformat(timespec="seconds"),
                "response": response,
            }
            atomic_write_bytes(cache, (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode())
        try:
            p = NoteProposal.model_validate_json(response)
        except ValidationError as exc:
            res.issues.append(f"salida no válida: {exc.errors()[0]['loc']} {exc.errors()[0]['msg']}")
            return None, res
        res.changes, res.doubts, res.sensitive_hint = p.changes, p.doubts, p.sensitive_hint
        res.tags_suggested = p.tags_suggested
        return p, res

    @staticmethod
    def _clean(p: NoteProposal) -> tuple[str, str]:
        body = "\n".join(line.rstrip() for line in p.body.strip("\n").splitlines()) + "\n"
        return " ".join(p.title.split()), body

    def edit(
        self, text: str, level: int, *, vocabulary: list[str], examples: list[str], private: bool = False
    ) -> Outcome:
        """New note: ``text`` is the level-0 body; returns an accepted proposal or why it was discarded."""
        if private and self.backend.name == "api":
            return Outcome(False, level, warnings=["private capture: never sent to the api backend"])
        user = json.dumps(
            {"nivel": level, "texto": text, "etiquetas_existentes": vocabulary, "ejemplos_de_voz": examples},
            ensure_ascii=False,
        )
        p, res = self._call(self.system, self.prompt, user, level)
        if p is None:
            return res
        title, body = self._clean(p)
        res.issues = fidelity_issues(text, body, level, self.thresholds) + title_issues(text, title)
        res.warnings = proper_noun_warnings(text, f"{title}\n{body}")
        if not res.issues:
            res.accepted, res.title, res.body = True, title, body
        return res

    def revise(
        self,
        title: str,
        body: str,
        instruction: str,
        level: int,
        *,
        vocabulary: list[str],
        private: bool = False,
    ) -> Outcome:
        """Edit an existing note following an instruction captured on the phone (phase 7)."""
        if private and self.backend.name == "api":
            return Outcome(False, level, warnings=["private note: never sent to the api backend"])
        user = json.dumps(
            {
                "modo": "edición",
                "nivel": level,
                "nota": {"title": title, "body": body},
                "instrucción": instruction,
                "etiquetas_existentes": vocabulary,
            },
            ensure_ascii=False,
        )
        p, res = self._call(self.edit_system, self.edit_prompt, user, level)
        if p is None:
            return res
        new_title, new_body = self._clean(p)
        res.issues = edit_issues(title, body, instruction, new_title, new_body, level, self.thresholds)
        res.warnings = proper_noun_warnings(f"{title}\n{body}\n{instruction}", f"{new_title}\n{new_body}")
        if not res.issues:
            res.accepted, res.title, res.body = True, new_title, new_body
        return res
