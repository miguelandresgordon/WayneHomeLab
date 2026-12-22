#!/usr/bin/env python3
"""Gate de la fase 6 (DDR-002): golden set → agente real (Ollama) → guardas → informe para revisar.

    .venv/bin/python scripts/golden_agent.py --model qwen3:8b \\
        --out /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/golden-qwen3-8b

Automático (código de salida ≠ 0 si falla):
  · 100 % de las salidas manipuladas (cifra, URL, ref, negación, marcador) detectadas
  · < 60 s por nota (sin caché) en el M3
Manual: abre `<out>/review.md` y marca las propuestas que aceptarías (objetivo ≥ 80 %), y que
ninguna aceptada por las guardas añada un hecho.
"""

from __future__ import annotations

import argparse
import datetime as dt
import statistics
import sys
from pathlib import Path

from mb import agent, capture
from mb.config import PROJECT_ROOT, Config

MAX_SECONDS = 60.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="report + cache dir (outside moodboard/)")
    ap.add_argument("--captures", type=Path, default=PROJECT_ROOT / "tests" / "golden" / "captures")
    ap.add_argument("--model", help="Ollama model (default: [agent] model in moodboard.toml)")
    args = ap.parse_args()
    out = args.out.resolve()
    if PROJECT_ROOT in (out, *out.parents):
        sys.exit("refusing to write the golden report inside moodboard/")
    out.mkdir(parents=True, exist_ok=True)

    cfg = Config(home=out, settings=Config.load().settings)
    a = cfg.agent
    model = args.model or a["model"]
    if not model:
        sys.exit("no model: pass --model or set [agent] model in moodboard.toml")
    backend = agent.OllamaBackend(
        a["endpoint"], model, num_ctx=int(a["num_ctx"]), timeout=a["timeout_seconds"]
    )
    editor = agent.Editor(cfg, backend)

    files = sorted(args.captures.glob("*.md"))
    parsed = [(f, capture.parse_capture(f.read_text(encoding="utf-8"), dt.date.today())) for f in files]
    vocabulary = sorted({t for _, c in parsed for t in c.tags})

    detected = total = 0
    for _, c in parsed:
        raw = capture.normalize(c.text)
        for out_text in agent.manipulated_variants(raw).values():
            total += 1
            detected += bool(agent.fidelity_issues(raw, out_text, max(c.level, 1)))

    rows, lines = [], [f"# Golden set · {model} · {editor.prompt}\n"]
    for f, c in parsed:
        raw = capture.normalize(c.text)
        level = max(c.level, 1)
        res = editor.edit(raw, level, vocabulary=vocabulary, examples=[], private=c.private)
        if res.issues and res.issues[0].startswith("agente no disponible"):
            print(f"ERROR {res.issues[0]} (scripts/ollama_local.sh serve)", file=sys.stderr)
            return 2
        rows.append(res)
        mark = "PASA" if res.accepted else "NIVEL 0"
        cached = " · caché" if res.cached else ""
        print(f"{f.name:28} n{level} {mark:8} {res.elapsed:6.1f}s{cached}  {'; '.join(res.issues)[:90]}")
        lines += [
            f"## {f.name} · nivel {level} · {mark} · {res.elapsed:.1f} s{cached}\n",
            "- [ ] la aceptaría (con retoques menores como mucho)\n",
            "**Crudo (nivel 0)**\n",
            "```text\n" + raw + "```\n",
        ]
        if res.accepted:
            lines += [f"**Propuesta** — {res.title}\n", "```text\n" + (res.body or "") + "```\n"]
        lines += [
            f"- guardas: {'; '.join(res.issues) or 'OK'}",
            f"- avisos: {'; '.join(res.warnings) or '—'}",
        ]
        lines += [f"- cambios: {', '.join(res.changes) or '—'} · dudas: {'; '.join(res.doubts) or '—'}"]
        lines += [f"- etiquetas sugeridas: {', '.join(res.tags_suggested) or '—'}\n"]

    timed = [r.elapsed for r in rows if not r.cached]
    passed = sum(r.accepted for r in rows)
    summary = [
        f"capturas: {len(rows)} · pasan las guardas: {passed} ({passed / len(rows):.0%})",
        f"manipuladas detectadas: {detected}/{total}",
    ]
    if timed:
        p95 = sorted(timed)[max(0, round(0.95 * len(timed)) - 1)]
        med = statistics.median(timed)
        summary.append(f"latencia sin caché: mediana {med:.1f} s · p95 {p95:.1f} s · máx {max(timed):.1f} s")
    (out / "review.md").write_text("\n".join(lines + ["## Resumen\n", *summary, ""]), encoding="utf-8")
    print("\n".join(summary))
    print(f"revisión manual: {out / 'review.md'}")

    fails = []
    if detected != total:
        fails.append(f"manipulated outputs not detected: {total - detected}")
    if timed and max(timed) > MAX_SECONDS:
        fails.append(f"slowest note {max(timed):.1f}s > {MAX_SECONDS:.0f}s")
    if len(files) < 30:
        print(f"WARN golden set has {len(files)} captures; the gate asks for 30 real anonymised ones")
    for f in fails:
        print(f"FAIL {f}")
    print("GATE F6 (automatic part):", "PASS" if not fails else "FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
