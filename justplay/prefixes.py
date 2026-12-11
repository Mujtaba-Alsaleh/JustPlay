"""Prefix directory layout: ~/Games/JustPlay/{global,GAME_A,GAME_B}."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import settings

_UNSAFE = re.compile(r"[^\w.-]+", re.UNICODE)
MAX_NAME = 48


def root(g: settings.GlobalSettings) -> Path:
    raw = (g.prefix_root or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "Games" / "JustPlay"


def ensure_base(g: settings.GlobalSettings) -> Path:
    r = root(g)
    r.mkdir(parents=True, exist_ok=True)
    return r


def sanitize(stem: str) -> str:
    name = _UNSAFE.sub("_", stem).strip("._- ")
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME].rstrip("._- ")
    return name or "game"


def dedicated_name(exe: Path, g: settings.GlobalSettings) -> str:
    """Directory name for a dedicated prefix, disambiguated on collision.

    Once a patch stores a prefix_name it stays stable; only a *later* exe
    sharing the same sanitized stem gets a short hash suffix.
    """
    base = sanitize(exe.stem) or "game"
    key = settings.entry_key(exe)
    for other_key, other in settings.iter_patches():
        if (
            other_key != key
            and other.prefix_mode == "dedicated"
            and other.prefix_name == base
        ):
            digest = hashlib.sha1(str(exe).encode("utf-8")).hexdigest()[:6]
            return f"{base}-{digest}"
    return base


def dir_for(
    g: settings.GlobalSettings,
    mode: str,
    name: str | None,
    exe: Path,
) -> Path:
    if mode == "dedicated":
        return root(g) / (name or dedicated_name(exe, g))
    return root(g) / "global"


def display(path: Path) -> str:
    """Human-friendly path with ~ for the home directory."""
    home = str(Path.home())
    text = str(path)
    if text == home:
        return "~"
    if text.startswith(home + "/"):
        return "~" + text[len(home) :]
    return text
