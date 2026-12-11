"""Unit tests for config.json loading (global settings)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from justplay import settings


class LoadGlobalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._saved = {
            key: os.environ.get(key)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")
        }
        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        os.environ["XDG_CACHE_HOME"] = str(base / "cache")
        self.config = base / "config" / "justplay" / "config.json"
        self.config.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _write(self, data: dict) -> None:
        self.config.write_text(json.dumps(data), encoding="utf-8")

    def test_missing_config_uses_defaults(self) -> None:
        g = settings.load_global()
        self.assertEqual(g.timeout, 10)
        self.assertEqual(g.proton, "auto")
        self.assertTrue(g.preflight)
        self.assertEqual(g.ui_scale, 1.0)

    def test_timeout_zero_disables_autoplay(self) -> None:
        self._write({"timeout": 0})
        self.assertEqual(settings.load_global().timeout, 0)

    def test_timeout_explicit_value(self) -> None:
        self._write({"timeout": 45})
        self.assertEqual(settings.load_global().timeout, 45)

    def test_timeout_negative_clamped_to_zero(self) -> None:
        self._write({"timeout": -3})
        self.assertEqual(settings.load_global().timeout, 0)

    def test_timeout_non_numeric_ignored(self) -> None:
        self._write({"timeout": "soon"})
        self.assertEqual(settings.load_global().timeout, 10)

    def test_full_default_config_roundtrips(self) -> None:
        # Every documented key loads back unchanged (the shipped config.json).
        self._write(
            {
                "proton": "auto",
                "gamescope": {"enabled": False, "args": ["-f"]},
                "timeout": 0,
                "extra_env": {},
                "preflight": True,
                "preflight_grace_ms": 700,
                "prefix_root": "",
                "ui_scale": 1.0,
            }
        )
        g = settings.load_global()
        self.assertEqual(g.timeout, 0)
        self.assertEqual(g.proton, "auto")
        self.assertFalse(g.gamescope.enabled)
        self.assertEqual(g.gamescope.args, ["-f"])
        self.assertEqual(g.extra_env, {})
        self.assertTrue(g.preflight)
        self.assertEqual(g.preflight_grace_ms, 700)
        self.assertEqual(g.prefix_root, "")
        self.assertEqual(g.ui_scale, 1.0)


class EnsureConfigTests(unittest.TestCase):
    """install must prefill config.json but never clobber a user's file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._saved = {
            key: os.environ.get(key)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")
        }
        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        os.environ["XDG_CACHE_HOME"] = str(base / "cache")
        self.config = settings.config_dir() / "config.json"

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def test_creates_full_default_config(self) -> None:
        path, created = settings.ensure_config()
        self.assertTrue(created)
        self.assertEqual(path, self.config)
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(
            set(data),
            {"proton", "gamescope", "timeout", "extra_env", "preflight",
             "preflight_grace_ms", "prefix_root", "ui_scale"},
        )
        # The written file must load back to the same defaults.
        g = settings.load_global()
        self.assertEqual(g, settings.GlobalSettings())

    def test_never_overwrites_existing_config(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text('{"timeout": 0, "ui_scale": 1.5}', encoding="utf-8")
        path, created = settings.ensure_config()
        self.assertFalse(created)
        self.assertEqual(
            self.config.read_text(encoding="utf-8"), '{"timeout": 0, "ui_scale": 1.5}'
        )
        g = settings.load_global()
        self.assertEqual(g.timeout, 0)
        self.assertEqual(g.ui_scale, 1.5)

    def test_idempotent(self) -> None:
        settings.ensure_config()
        _path, created = settings.ensure_config()
        self.assertFalse(created)


if __name__ == "__main__":
    unittest.main()
