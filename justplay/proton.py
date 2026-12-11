"""Discover installed Proton builds for the Edit dialog dropdown."""
from __future__ import annotations

from pathlib import Path


def _steam_roots() -> list[Path]:
    home = Path.home()
    candidates = [
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".steam" / "debian-installation",
        home / ".local" / "share" / "Steam",
    ]
    roots: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        roots.append(candidate)
    return roots


def _is_tool(path: Path) -> bool:
    return (path / "proton").is_file() or (path / "toolmanifest.vdf").is_file()


def discover() -> list[tuple[str, str]]:
    """Sorted (name, absolute path) of every installed compatibility tool."""
    found: dict[str, str] = {}
    for root in _steam_roots():
        compat = root / "compatibilitytools.d"
        if compat.is_dir():
            for entry in sorted(compat.iterdir()):
                if entry.is_dir() and _is_tool(entry):
                    found.setdefault(entry.name, str(entry))
        common = root / "steamapps" / "common"
        if common.is_dir():
            for entry in sorted(common.glob("Proton*")):
                if entry.is_dir() and _is_tool(entry):
                    found.setdefault(entry.name, str(entry))
    return sorted(found.items())
