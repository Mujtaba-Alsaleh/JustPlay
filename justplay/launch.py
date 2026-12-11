"""Replace the current process with the launch command (zero footprint after)."""
from __future__ import annotations

import os
import shutil

from .command import LaunchSpec


def exec_launch(spec: LaunchSpec) -> int:
    executable = shutil.which(spec.argv[0]) or spec.argv[0]
    try:
        os.execvpe(executable, spec.argv, spec.env)
    except OSError as exc:
        print(f"justplay: failed to launch {spec.argv[0]}: {exc}")
        return 1
    return 0  # unreachable; execvpe replaces the process
