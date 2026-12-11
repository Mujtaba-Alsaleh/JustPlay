"""Pure launch-command builder: (global settings, entry patch, exe) -> (argv, env).

No filesystem writes, no process spawning — trivially unit-testable.
"""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from . import prefixes, settings

# umu reads these from the environment; we own them deterministically so a
# stray shell export can never leak into a launch.
UMU_ENV_KEYS = ("WINEPREFIX", "GAMEID", "STORE", "PROTONPATH")


@dataclass
class LaunchSpec:
    argv: list[str]
    env: dict[str, str]
    prefix: Path
    managed: dict[str, str]  # the umu env vars we set, for print/tests

    def shell_repr(self) -> str:
        parts = [f"{k}={shlex.quote(v)}" for k, v in self.managed.items()]
        parts += [shlex.quote(a) for a in self.argv]
        return " ".join(parts)


def effective_proton(g: settings.GlobalSettings, patch: settings.EntryPatch) -> str:
    value = patch.proton if patch.proton is not None else g.proton
    return (value or "").strip()


def build_launch(
    g: settings.GlobalSettings,
    patch: settings.EntryPatch,
    exe: Path,
) -> LaunchSpec:
    mode = patch.prefix_mode or "global"
    name = patch.prefix_name if mode == "dedicated" else None
    prefix = prefixes.dir_for(g, mode, name, exe)

    env = dict(os.environ)
    for key in UMU_ENV_KEYS:
        env.pop(key, None)
    # Global escape hatch first; explicit per-entry values win over it.
    for key, value in g.extra_env.items():
        env[str(key)] = str(value)

    env["WINEPREFIX"] = str(prefix)
    managed: dict[str, str] = {"WINEPREFIX": str(prefix)}

    if patch.gameid:
        env["GAMEID"] = patch.gameid
        managed["GAMEID"] = patch.gameid
    if patch.store:
        env["STORE"] = patch.store
        managed["STORE"] = patch.store

    proton = effective_proton(g, patch)
    if proton and proton != "auto":
        env["PROTONPATH"] = proton
        managed["PROTONPATH"] = proton

    use_gamescope = (
        patch.gamescope if patch.gamescope is not None else g.gamescope.enabled
    )
    argv = ["umu-run", str(exe), *(patch.args or [])]
    if use_gamescope:
        argv = ["gamescope", *g.gamescope.args, "--", *argv]

    return LaunchSpec(argv=argv, env=env, prefix=prefix, managed=managed)
