"""Configuration: global settings and per-entry override patches.

Layout:
  $XDG_CONFIG_HOME/justplay/config.json          global settings
  $XDG_CONFIG_HOME/justplay/entries/<sha1>.json  sparse per-exe override patch
  $XDG_CACHE_HOME/justplay/                      umu-database CSV cache
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

ENTRIES_DIRNAME = "entries"


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "justplay"


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "justplay"


def entries_dir() -> Path:
    return config_dir() / ENTRIES_DIRNAME


@dataclass
class GamescopeSettings:
    enabled: bool = False
    args: list[str] = field(default_factory=lambda: ["-f"])


@dataclass
class GlobalSettings:
    proton: str = "auto"  # "auto" -> let umu use UMU-Proton (stable), or path/name/codename
    gamescope: GamescopeSettings = field(default_factory=GamescopeSettings)
    timeout: int = 10  # seconds on the dialog before auto-Play; 0 = never (click Play)
    extra_env: dict[str, str] = field(default_factory=dict)
    preflight: bool = True  # run umu-run "" warm-up before the dialog
    preflight_grace_ms: int = 700  # show "Checking" only this long before "Updating"
    prefix_root: str = ""  # empty -> ~/Games/JustPlay
    ui_scale: float = 1.0  # manual UI size multiplier for HiDPI screens


@dataclass
class EntryPatch:
    """Sparse override for one exe. Absent fields inherit the global setting."""

    prefix_mode: str | None = None  # "global" | "dedicated"
    prefix_name: str | None = None  # dedicated dir name, e.g. GAME_A
    gameid: str | None = None  # umu-database id for protonfixes
    store: str | None = None  # umu-database store id
    proton: str | None = None  # None = inherit, "" = force auto (Proton Stable)
    gamescope: bool | None = None  # None = inherit global
    args: list[str] | None = None  # extra args appended after the exe

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.prefix_mode:
            out["prefix_mode"] = self.prefix_mode
        if self.prefix_name:
            out["prefix_name"] = self.prefix_name
        if self.gameid:
            out["gameid"] = self.gameid
        if self.store:
            out["store"] = self.store
        if self.proton is not None:
            out["proton"] = self.proton
        if self.gamescope is not None:
            out["gamescope"] = self.gamescope
        if self.args:
            out["args"] = list(self.args)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EntryPatch:
        known = {
            k: data[k]
            for k in (
                "prefix_mode",
                "prefix_name",
                "gameid",
                "store",
                "proton",
                "gamescope",
                "args",
            )
            if k in data
        }
        patch = cls(**known)
        if patch.args is not None:
            patch.args = [str(a) for a in patch.args]
        return patch

    def copy(self) -> EntryPatch:
        return replace(self, args=list(self.args) if self.args is not None else None)


# --------------------------------------------------------------------------- #
# Global settings
# --------------------------------------------------------------------------- #

def _config_path() -> Path:
    return config_dir() / "config.json"


def load_global() -> GlobalSettings:
    g = GlobalSettings()
    path = _config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return g
    if not isinstance(data, dict):
        return g
    if isinstance(data.get("proton"), str):
        g.proton = data["proton"]
    if isinstance(data.get("gamescope"), dict):
        gs = data["gamescope"]
        g.gamescope = GamescopeSettings(
            enabled=bool(gs.get("enabled", False)),
            args=[str(a) for a in gs.get("args", ["-f"])] or ["-f"],
        )
    if isinstance(data.get("timeout"), (int, float)):
        g.timeout = max(0, int(data["timeout"]))  # 0 = no auto-Play
    if isinstance(data.get("extra_env"), dict):
        g.extra_env = {str(k): str(v) for k, v in data["extra_env"].items()}
    if isinstance(data.get("preflight"), bool):
        g.preflight = data["preflight"]
    if isinstance(data.get("preflight_grace_ms"), (int, float)):
        g.preflight_grace_ms = max(0, int(data["preflight_grace_ms"]))
    if isinstance(data.get("prefix_root"), str):
        g.prefix_root = data["prefix_root"]
    if isinstance(data.get("ui_scale"), (int, float)) and data["ui_scale"] > 0:
        g.ui_scale = min(4.0, max(0.5, float(data["ui_scale"])))
    return g


def ensure_config() -> tuple[Path, bool]:
    """Create config.json from code defaults if missing.

    Returns (path, created). An existing config is never touched — users
    hand-edit it, and their values must survive re-installs.
    """
    path = _config_path()
    if path.is_file():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    g = GlobalSettings()
    data: dict[str, Any] = {
        "proton": g.proton,
        "gamescope": {"enabled": g.gamescope.enabled, "args": list(g.gamescope.args)},
        "timeout": g.timeout,
        "extra_env": dict(g.extra_env),
        "preflight": g.preflight,
        "preflight_grace_ms": g.preflight_grace_ms,
        "prefix_root": g.prefix_root,
        "ui_scale": g.ui_scale,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path, True


# --------------------------------------------------------------------------- #
# Per-entry patches
# --------------------------------------------------------------------------- #

def entry_key(exe: Path) -> str:
    return hashlib.sha1(str(exe).encode("utf-8")).hexdigest()[:16]


def patch_path(exe: Path) -> Path:
    return entries_dir() / f"{entry_key(exe)}.json"


def patch_exists(exe: Path) -> bool:
    return patch_path(exe).is_file()


def load_patch(exe: Path) -> EntryPatch:
    path = patch_path(exe)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return EntryPatch()
    if not isinstance(data, dict):
        return EntryPatch()
    return EntryPatch.from_dict(data)


def save_patch(exe: Path, patch: EntryPatch) -> Path:
    path = patch_path(exe)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(patch.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    tmp.replace(path)
    return path


def delete_patch(exe: Path) -> bool:
    path = patch_path(exe)
    try:
        path.unlink()
        return True
    except OSError:
        return False


def iter_patches() -> list[tuple[str, EntryPatch]]:
    """All saved patches as (entry_key, patch)."""
    out: list[tuple[str, EntryPatch]] = []
    directory = entries_dir()
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append((path.stem, EntryPatch.from_dict(data)))
    return out
