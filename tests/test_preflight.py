"""Unit tests for pre-flight blocker detection and the stall/ready/error phases."""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from justplay import preflight


class FindBlockersTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.prefix = str(base / "prefix")
        (base / "prefix").mkdir()
        self._saved_umu_local = os.environ.get("UMU_LOCAL")
        os.environ["UMU_LOCAL"] = str(base / "umu-local")
        self._procs: list[subprocess.Popen[str]] = []

    def tearDown(self) -> None:
        for proc in self._procs:
            proc.kill()
            proc.wait()
            if proc.stdout is not None:
                proc.stdout.close()
        if self._saved_umu_local is None:
            os.environ.pop("UMU_LOCAL", None)
        else:
            os.environ["UMU_LOCAL"] = self._saved_umu_local
        self._tmp.cleanup()

    def _flock_holder(self) -> subprocess.Popen[str]:
        """A separate process that takes pfx.lock and holds it."""
        code = (
            "import fcntl, sys, time\n"
            "f = open(sys.argv[1], 'w')\n"
            "fcntl.flock(f, fcntl.LOCK_EX)\n"
            "print('locked', flush=True)\n"
            "time.sleep(120)\n"
        )
        lock = str(Path(self.prefix) / "pfx.lock")
        proc = subprocess.Popen(
            ["python3", "-c", code, lock],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        proc.stdout.readline()  # block until the flock is actually taken
        self._procs.append(proc)
        return proc

    def test_flock_holder_detected(self) -> None:
        holder = self._flock_holder()
        found = preflight.find_blockers(self.prefix, set())
        self.assertTrue(any("lock held" in f for f in found), found)
        self.assertTrue(any(f"pid {holder.pid}" in f for f in found), found)

    def test_flock_holder_excluded_when_in_roots(self) -> None:
        holder = self._flock_holder()
        self.assertEqual(preflight.find_blockers(self.prefix, {holder.pid}), [])

    def test_flock_holder_excluded_as_descendant(self) -> None:
        self._flock_holder()
        # the holder is a child of the test process -> excluded via roots
        self.assertEqual(preflight.find_blockers(self.prefix, {os.getpid()}), [])

    def test_process_using_prefix_detected(self) -> None:
        proc = subprocess.Popen(
            ["sleep", "60"], env={**os.environ, "WINEPREFIX": self.prefix}
        )
        self._procs.append(proc)
        found = preflight.find_blockers(self.prefix, set())
        self.assertTrue(any(f"pid {proc.pid}" in f for f in found), found)

    def test_own_descendants_excluded(self) -> None:
        proc = subprocess.Popen(
            ["sleep", "60"], env={**os.environ, "WINEPREFIX": self.prefix}
        )
        self._procs.append(proc)
        self.assertEqual(preflight.find_blockers(self.prefix, {os.getpid()}), [])

    def test_clean_prefix_has_no_blockers(self) -> None:
        self.assertEqual(preflight.find_blockers(self.prefix, {os.getpid()}), [])


class PreflightPhaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.prefix = str(base / "pfx")
        self._saved_umu_local = os.environ.get("UMU_LOCAL")
        os.environ["UMU_LOCAL"] = str(base / "umu-local")
        self._pf: preflight.Preflight | None = None

    def tearDown(self) -> None:
        if self._pf is not None:
            self._pf.terminate()
        if self._saved_umu_local is None:
            os.environ.pop("UMU_LOCAL", None)
        else:
            os.environ["UMU_LOCAL"] = self._saved_umu_local
        self._tmp.cleanup()

    def _pf_for(self, argv: tuple[str, ...], **kwargs: object) -> preflight.Preflight:
        env = {**os.environ, "WINEPREFIX": self.prefix}
        self._pf = preflight.Preflight(env, argv=argv, **kwargs)  # type: ignore[arg-type]
        return self._pf

    def _wait(self, pf: preflight.Preflight, phases: set[str], timeout: float = 5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            phase, msg = pf.poll()
            if phase in phases:
                return phase, msg
            time.sleep(0.05)
        return pf.poll()

    def test_ready_when_child_exits_cleanly(self) -> None:
        pf = self._pf_for(("true",))
        pf.start()
        phase, _msg = self._wait(pf, {"ready", "error"})
        self.assertEqual(phase, "ready")

    def test_fatal_stderr_reports_error(self) -> None:
        pf = self._pf_for(
            ("sh", "-c", "echo 'Traceback (most recent call last)' >&2")
        )
        pf.start()
        phase, msg = self._wait(pf, {"ready", "error"})
        self.assertEqual(phase, "error")
        self.assertIn("Traceback", msg)

    def test_silent_child_goes_stalled(self) -> None:
        pf = self._pf_for(("sleep", "60"), stall_s=0.3, max_s=999.0)
        pf.start()
        phase, msg = self._wait(pf, {"stalled"}, timeout=3.0)
        self.assertEqual(phase, "stalled")
        self.assertIn("no umu output", msg)

    def test_blocked_start_reports_blocker_then_recovers(self) -> None:
        pf = self._pf_for(("sleep", "60"), stall_s=0.3)
        with mock.patch(
            "justplay.preflight.find_blockers", return_value=["pid 42: fake blocker"]
        ):
            pf.start()
            phase, msg = pf.poll()
            self.assertEqual(phase, "stalled")
            self.assertIn("fake blocker", msg)
            self.assertFalse(pf._spawned)  # never spawned while blocked

        # Blocker clears -> the throttled rescan spawns the child and the
        # check proceeds to a normal phase.
        with mock.patch("justplay.preflight.find_blockers", return_value=[]):
            pf._last_scan_at = 0.0  # bypass the scan throttle for the test
            phase, _msg = self._wait(pf, {"checking", "updating", "ready"})
            self.assertIn(phase, {"checking", "updating", "ready"})

    def test_terminate_before_spawn_is_safe(self) -> None:
        pf = self._pf_for(("sleep", "60"))
        with mock.patch(
            "justplay.preflight.find_blockers", return_value=["pid 1: blocked"]
        ):
            pf.start()
            pf.terminate()
            # A terminated pre-flight must never spawn afterwards.
            pf._last_scan_at = 0.0
            with mock.patch("justplay.preflight.find_blockers", return_value=[]):
                pf._try_spawn(force=True)
            self.assertFalse(pf._spawned)


if __name__ == "__main__":
    unittest.main()
