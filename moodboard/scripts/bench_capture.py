#!/usr/bin/env python3
"""Gate de la fase 5 (DDR-002): captura → propuesta con `moodboard watch` real, en una raíz aislada.

    .venv/bin/python scripts/bench_capture.py --home /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/f5

Simula la reconexión tras «modo avión»: llegan 20 capturas a la vez, 5 reintentos del Atajo con el
mismo texto y otro nombre, temporales de Syncthing y una captura que se sigue escribiendo 25 s.
Cuando están las propuestas, Syncthing «reentrega» 3 capturas ya archivadas. Umbrales:

  · 20 capturas → 20 propuestas en < 120 s
  · libro sin duplicados (20 + la lenta = 21 entradas), reintentos y reentregas descartados
  · ni un sync-conflict; los temporales de Syncthing siguen intactos
  · la captura a medio escribir no se ingiere mientras cambia, y sí después
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mb.config import PROJECT_ROOT

MAX_SECONDS = 120
WORDS = ["luz", "sombra", "lino", "barro", "cal", "azul", "madera", "mercado", "ventana", "tarde", "textura"]
TEMPS = [".syncthing.20261215T095900-tmp1.md.tmp", "~syncthing~20261215T095901-tmp2.md.tmp"]
SLOW = "20261215T100000-slow"


def _ledger(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


def _proposals(staging: Path) -> list[Path]:
    if not staging.is_dir():
        return []
    return [d for d in staging.iterdir() if d.is_dir() and not d.name.startswith("_")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--home", type=Path, required=True)
    args = ap.parse_args()
    home = args.home.resolve()
    if PROJECT_ROOT in (home, *home.parents):
        sys.exit("refusing to benchmark inside moodboard/")
    if home.exists():
        shutil.rmtree(home)
    for d in ("inbox", "capture/inbox"):
        (home / d).mkdir(parents=True)
    shutil.copy(PROJECT_ROOT / "moodboard.toml", home / "moodboard.toml")
    inbox = home / "capture" / "inbox"
    rnd = random.Random(7)

    captures = []
    for i in range(20):
        name = f"20261215T08{i:02d}00-{'abcdefgh'[i % 8]}{i:03d}.md"
        text = " ".join(rnd.choice(WORDS) for _ in range(12)) + f" #{rnd.choice(WORDS)}\n"
        captures.append((name, text))
    for name, text in captures:
        (inbox / name).write_text(text, encoding="utf-8")
    for i, (_, text) in enumerate(captures[:5]):  # Shortcut retried: same text, new timestamped name
        (inbox / f"20261215T0900{i:02d}-r{i:03d}.md").write_text(text, encoding="utf-8")
    for t in TEMPS:
        (inbox / t).write_text("partial", encoding="utf-8")
    slow = inbox / f"{SLOW}.md"
    slow.write_text("captura que aún se está escribiendo", encoding="utf-8")

    env = {**os.environ, "MOODBOARD_HOME": str(home)}
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [sys.executable, str(PROJECT_ROOT / "tools" / "moodboard.py"), "watch"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    ledger, staging = home / "capture" / "ledger.jsonl", home / "staging" / "notes"
    fails: list[str] = []
    slow_early = redelivered = False
    t_20 = None
    try:
        while time.monotonic() - t0 < MAX_SECONDS + 60:
            elapsed = time.monotonic() - t0
            slow_in = any(e["capture_id"] == f"c-{SLOW}" for e in _ledger(ledger))
            if elapsed < 25:
                with slow.open("a", encoding="utf-8") as fh:
                    fh.write(" …")
                slow_early = slow_early or slow_in
            if t_20 is None and len(_proposals(staging)) >= 20:
                t_20 = elapsed
            if t_20 is not None and not redelivered:
                for name, text in captures[:3]:  # Syncthing re-delivers already archived files
                    (inbox / name).write_text(text, encoding="utf-8")
                redelivered, t_re = True, elapsed
            if redelivered and slow_in and elapsed - t_re > 15:
                break
            time.sleep(0.5)
    finally:
        proc.terminate()
        out, _ = proc.communicate(timeout=10)

    entries = _ledger(ledger)
    shas = [e["sha256"] for e in entries]
    left = sorted(p.name for p in inbox.iterdir())
    conflicts = [p for p in home.rglob("*") if "sync-conflict" in p.name]
    print(f"capture → 20 proposals: {t_20:.1f}s" if t_20 else "capture → 20 proposals: never")
    print(f"ledger: {len(entries)} entries ({len(set(shas))} unique); proposals: {len(_proposals(staging))}")
    print(f"left in capture/inbox: {left}")
    if t_20 is None or t_20 > MAX_SECONDS:
        fails.append(f"20 proposals not ready within {MAX_SECONDS}s")
    if len(shas) != len(set(shas)) or len(entries) != 21:
        fails.append(f"expected 21 unique ledger entries, got {len(entries)} ({len(set(shas))} unique)")
    if len(_proposals(staging)) != 21:
        fails.append("expected 21 proposals")
    if slow_early:
        fails.append("a capture still being written was ingested")
    if conflicts:
        fails.append(f"sync-conflict files: {conflicts}")
    if left != sorted(TEMPS):
        fails.append("only Syncthing temporaries should remain in capture/inbox")
    if proc.returncode not in (0, -15):
        fails.append(f"watch exited with {proc.returncode}:\n{out}")
    for f in fails:
        print(f"FAIL {f}")
    print("GATE F5:", "PASS" if not fails else "FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
