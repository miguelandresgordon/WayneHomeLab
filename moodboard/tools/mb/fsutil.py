"""Atomic, deterministic file helpers shared by every command."""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

_SCOPE: contextvars.ContextVar[tuple[Path, ...] | None] = contextvars.ContextVar("write_scope", default=None)


class WriteScopeError(PermissionError):
    """A command tried to write outside the roots it is allowed to touch (DDR-002 write boundaries)."""


@contextlib.contextmanager
def write_scope(*roots: Path) -> Iterator[None]:
    """Restrict every write made through this module to ``roots`` for the duration of the block."""
    token = _SCOPE.set(tuple(r.resolve() for r in roots))
    try:
        yield
    finally:
        _SCOPE.reset(token)


def guard(path: Path) -> Path:
    """Raise :class:`WriteScopeError` if ``path`` lies outside the active write scope."""
    roots = _SCOPE.get()
    if roots is not None:
        target = path.resolve() if path.exists() else path.parent.resolve() / path.name
        if not any(target == r or r in target.parents for r in roots):
            raise WriteScopeError(f"write outside allowed roots: {path}")
    return path


def append_line(path: Path, line: str) -> None:
    guard(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line.rstrip("\n") + "\n")


def atomic_write_bytes(path: Path, data: bytes) -> bool:
    """Write ``data`` to ``path`` via temp file + ``os.replace``. Returns False if content was unchanged."""
    guard(path)
    if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True


def tree_hash(root: Path, skip: frozenset[str] = frozenset({".gen"})) -> str:
    """SHA-256 over relative paths and bytes of every file under ``root`` (symlinks followed)."""
    h = hashlib.sha256()
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        files.extend(Path(dirpath) / f for f in filenames)
    for f in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        h.update(f.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(f.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def publish_tree(out: Path, name: str, files: dict[str, bytes]) -> Path:
    """Publish ``files`` as ``out/<name>`` atomically.

    Content goes to ``out/.gen/<name>-<hash>/`` (content-addressed, written once) and
    ``out/<name>`` is a relative symlink swapped with ``os.replace``. ``out`` itself is never
    replaced, so a bind mount of it keeps seeing the new tree. Only the current and the
    previous generation are kept (a client mid-scroll may still be reading the previous one).
    """
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode() + b"\0" + files[rel] + b"\0")
    gen_root = out / ".gen"
    gen_root.mkdir(parents=True, exist_ok=True)
    gen = gen_root / f"{name}-{h.hexdigest()[:16]}"
    if not gen.is_dir():
        tmp = Path(tempfile.mkdtemp(dir=gen_root, prefix=f".tmp-{name}-"))
        for rel, data in files.items():
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            os.chmod(dst, 0o644)
        os.chmod(tmp, 0o755)
        os.rename(tmp, gen)
    link = out / name
    previous = os.readlink(link) if link.is_symlink() else None
    if link.exists() and not link.is_symlink():  # legacy real directory: move it aside once
        os.rename(link, gen_root / f"{name}-legacy-{os.getpid()}")
    target = os.path.relpath(gen, out)
    if previous != target:
        tmp_link = out / f".{name}.tmp-link-{os.getpid()}"
        tmp_link.unlink(missing_ok=True)
        os.symlink(target, tmp_link)
        os.replace(tmp_link, link)
    survivors = {gen.name} | ({Path(previous).name} if previous else set())
    for old in gen_root.glob(f"{name}-*"):
        if old.name not in survivors:
            shutil.rmtree(old, ignore_errors=True)
    return gen
