"""Pre-flight warm-up: run `umu-run ""` so runtime/Proton downloads happen in a
visible waiting state instead of silently stalling the real launch.

umu's documented createprefix mode runs the full setup path (network probe,
Steam Runtime install/update, UMU-Proton download/update, prefix creation) and
then exits — perfect for a check-before-dialog step.

Because umu blocks forever on flock(2) (pfx.lock / umu.lock) and on a busy
wineserver, the check is protected three ways so the dialog can never hang:
  1. before spawning: scan for lock holders / other Wine processes in the
     prefix and report "stalled" immediately instead of blocking
  2. while running: no stderr output for `stall_s` seconds -> "stalled"
     (recoverable: if output resumes the phase goes back to updating/ready)
  3. hard wall-clock cap of `max_s`
"stalled" is not terminal — the UI shows a warning, enables the buttons and
keeps polling; the child keeps running and may still finish.
"""
from __future__ import annotations

import atexit
import os
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

CHECKING_MSG = "Checking runtime & Proton…"
UPDATING_MSG = "Updating runtime / Proton…"

STALL_S = 60.0  # no stderr output this long -> possible block
MAX_S = 600.0  # wall-clock cap for the whole check
SCAN_INTERVAL_S = 2.0  # min seconds between /proc scans while stalled

_FATAL_PATTERNS = (
    "traceback (most recent call last)",
    "no module named",
    "has not been setup",
    "not set or is empty",
    "failed to match",
    "permission denied",
    "command not found",
)

_UPDATE_PATTERNS = (
    "download",
    "installing",
    "extract",
    "setting up",
    "fetch",
    "unpack",
    "update",
)


# --------------------------------------------------------------------------- #
# Blocker detection
# --------------------------------------------------------------------------- #

def _umu_local() -> Path:
    return Path(os.environ.get("UMU_LOCAL") or Path.home() / ".local" / "share" / "umu")


def _pid_label(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        cmd = raw.replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        cmd = ""
    return f"pid {pid}: {cmd[:70]}" if cmd else f"pid {pid}"


def _is_descendant(pid: int, roots: set[int]) -> bool:
    """True if pid is one of roots or descends from one of them."""
    current = pid
    seen: set[int] = set()
    while current > 1 and current not in seen:
        if current in roots:
            return True
        seen.add(current)
        try:
            stat = Path(f"/proc/{current}/stat").read_text()
            # "pid (comm) state ppid ..." — comm may contain spaces/parens
            fields = stat.rsplit(")", 1)[-1].split()
            current = int(fields[1])
        except (OSError, ValueError, IndexError):
            return False
    return False


def find_blockers(prefix: str, roots: set[int]) -> list[str]:
    """Processes that can block our umu run, as human-readable labels.

    roots (and their descendants) are excluded — those are our own children.
    Two sources:
      * exclusive flock holders of umu's lock files (umu blocks on these
        indefinitely with no timeout)
      * any other process with WINEPREFIX set to this prefix (a running or
        wedged wine/wineserver session)
    """
    found: list[str] = []
    seen_pids: set[int] = set()

    def note(pid: int, why: str) -> None:
        if pid <= 0 or pid in seen_pids or pid in roots:
            return
        if _is_descendant(pid, roots):
            return
        seen_pids.add(pid)
        found.append(f"{why} — {_pid_label(pid)}")

    # 1) holders of umu's exclusive flocks
    if prefix:
        wanted: set[str] = set()
        for path in (
            Path(prefix) / "pfx.lock",
            _umu_local() / "umu.lock",
            _umu_local() / "compatibilitytools.d.lock",
        ):
            try:
                st = path.stat()
            except OSError:
                continue
            wanted.add(f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}")
        if wanted:
            try:
                locks = Path("/proc/locks").read_text()
            except OSError:
                locks = ""
            for line in locks.splitlines():
                parts = line.split()
                # <id>: FLOCK ADVISORY WRITE <pid> <dev:inode> <offset> <end>
                if len(parts) >= 6 and parts[1] == "FLOCK" and parts[5] in wanted:
                    try:
                        note(int(parts[4]), "umu lock held by another process")
                    except ValueError:
                        continue

    # 2) other processes running inside the same prefix
    if prefix:
        markers = {f"WINEPREFIX={prefix}".encode()}
        real = os.path.realpath(prefix)
        if real != prefix:
            markers.add(f"WINEPREFIX={real}".encode())
        try:
            entries = list(os.scandir("/proc"))
        except OSError:
            entries = []
        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid in roots:
                continue
            try:
                with open(f"/proc/{pid}/environ", "rb") as handle:
                    env = handle.read()
            except OSError:
                continue
            if any(marker in env for marker in markers):
                note(pid, "another process is using this prefix")
    return found


# --------------------------------------------------------------------------- #
# The check itself
# --------------------------------------------------------------------------- #

class Preflight:
    """Background `umu-run ""` run with a parsed status snapshot."""

    def __init__(
        self,
        env: dict[str, str],
        grace_ms: int = 700,
        argv: tuple[str, ...] = ("umu-run", ""),
        stall_s: float = STALL_S,
        max_s: float = MAX_S,
    ) -> None:
        self.env = env
        self.prefix = env.get("WINEPREFIX", "")
        self.grace_ms = grace_ms
        self.argv = list(argv)
        self.stall_s = stall_s
        self.max_s = max_s
        self._lock = threading.Lock()
        self._started_at: float | None = None
        self._last_output_at: float | None = None
        self._last_scan_at = 0.0
        self._done = False
        self._fatal = False
        self._update_seen = False
        self._last_line = ""
        self._spawned = False
        self._proc: subprocess.Popen[str] | None = None
        self._terminated = False
        self._blockers: list[str] = []

    # ---- lifecycle -------------------------------------------------------- #

    def start(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._started_at = now
            self._last_output_at = now
        # Abort/exit must not orphan the warm-up child.
        atexit.register(self.terminate)
        self._try_spawn(force=True)

    def _child_pid(self) -> int | None:
        with self._lock:
            return self._proc.pid if self._proc is not None else None

    def _roots(self) -> set[int]:
        roots = {os.getpid()}
        with self._lock:
            if self._proc is not None:
                roots.add(self._proc.pid)
        return roots

    def _try_spawn(self, force: bool = False) -> bool:
        """Scan for blockers (throttled) and spawn the child once clear."""
        with self._lock:
            if self._spawned or self._done or self._terminated:
                return self._spawned
            need_scan = force or (time.monotonic() - self._last_scan_at) >= SCAN_INTERVAL_S
            if need_scan:
                self._last_scan_at = time.monotonic()

        if need_scan:
            blockers = find_blockers(self.prefix, self._roots())
            with self._lock:
                self._blockers = blockers

        with self._lock:
            if self._blockers or self._spawned or self._done or self._terminated:
                return self._spawned
            self._spawned = True
            now = time.monotonic()
            self._started_at = now
            self._last_output_at = now
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def terminate(self) -> None:
        """Stop the warm-up child if it is still running (no-op once done)."""
        with self._lock:
            self._terminated = True
            proc = self._proc
            done = self._done
        if proc is None or done or proc.poll() is not None:
            return
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                proc.kill()

    # ---- worker ----------------------------------------------------------- #

    def _run(self) -> None:
        try:
            proc = subprocess.Popen(
                self.argv,
                env=self.env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            with self._lock:
                self._last_line = str(exc)
                self._fatal = True
                self._done = True
            return

        with self._lock:
            self._proc = proc
            already_terminated = self._terminated
        if already_terminated:
            # Exited between spawn and registration — do not leave it behind.
            with suppress(ProcessLookupError):
                proc.terminate()

        assert proc.stderr is not None
        for line in proc.stderr:
            line = line.strip()
            if not line:
                continue
            low = line.lower()
            with self._lock:
                self._last_line = line[:160]
                self._last_output_at = time.monotonic()
                if any(pattern in low for pattern in _FATAL_PATTERNS):
                    self._fatal = True
                if any(pattern in low for pattern in _UPDATE_PATTERNS):
                    self._update_seen = True
        proc.wait()
        with self._lock:
            self._done = True

    # ---- observation ------------------------------------------------------ #

    def _rescan(self) -> None:
        """Refresh the blocker list (throttled); called from poll()."""
        with self._lock:
            if time.monotonic() - self._last_scan_at < SCAN_INTERVAL_S:
                return
            self._last_scan_at = time.monotonic()
        blockers = find_blockers(self.prefix, self._roots())
        with self._lock:
            self._blockers = blockers

    def poll(self) -> tuple[str, str]:
        """Return (phase, message): checking | updating | stalled | ready | error."""
        with self._lock:
            done = self._done
            fatal = self._fatal
            update_seen = self._update_seen
            last = self._last_line
            started = self._started_at
            last_out = self._last_output_at
            spawned = self._spawned
            blockers = list(self._blockers)

        if done:
            if fatal:
                return "error", last or "umu setup failed"
            return "ready", last

        now = time.monotonic()

        # Blocked before spawning: report the blocker instead of hanging.
        if not spawned:
            self._try_spawn()  # throttled rescan; spawns once blockers clear
            with self._lock:
                spawned = self._spawned
                blockers = list(self._blockers)
            if not spawned:
                detail = "; ".join(blockers) if blockers else "waiting for a free prefix"
                return "stalled", detail

        quiet = now - (last_out if last_out is not None else now)
        total = now - (started if started is not None else now)
        if quiet > self.stall_s or total > self.max_s:
            self._rescan()
            with self._lock:
                blockers = list(self._blockers)
                last = self._last_line
            if blockers:
                return "stalled", "; ".join(blockers)
            if total > self.max_s:
                return "stalled", f"still running after {int(total)}s — {last}"
            return "stalled", f"no umu output for {int(quiet)}s — {last}"

        elapsed_ms = 0.0
        if started is not None:
            elapsed_ms = (now - started) * 1000
        if update_seen or elapsed_ms >= self.grace_ms:
            return "updating", last or UPDATING_MSG
        return "checking", CHECKING_MSG
