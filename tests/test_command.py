"""Unit tests for the pure launch-command builder and prefix layout."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from justplay import command, prefixes, settings


class EnvIsolatedTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._saved_env = {
            key: os.environ.get(key)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")
        }
        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        os.environ["XDG_CACHE_HOME"] = str(base / "cache")
        self.g = settings.GlobalSettings(prefix_root=str(base / "Games" / "JustPlay"))
        self.exe = Path("/games/GAME_A.exe")

    def tearDown(self) -> None:
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()


class BuildLaunchTests(EnvIsolatedTestCase):
    def test_defaults_use_global_shared_prefix(self) -> None:
        spec = command.build_launch(self.g, settings.EntryPatch(), self.exe)
        self.assertEqual(spec.argv, ["umu-run", "/games/GAME_A.exe"])
        self.assertTrue(spec.prefix.as_posix().endswith("Games/JustPlay/global"))
        self.assertEqual(spec.managed["WINEPREFIX"], str(spec.prefix))
        self.assertNotIn("GAMEID", spec.managed)
        self.assertNotIn("STORE", spec.managed)
        self.assertNotIn("PROTONPATH", spec.managed)

    def test_gameid_and_store_are_managed(self) -> None:
        patch = settings.EntryPatch(gameid="umu-397540", store="steam")
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertEqual(spec.managed["GAMEID"], "umu-397540")
        self.assertEqual(spec.managed["STORE"], "steam")
        self.assertEqual(spec.env["GAMEID"], "umu-397540")

    def test_proton_from_patch_overrides_global(self) -> None:
        self.g.proton = "GE-Proton"
        patch = settings.EntryPatch(proton="/opt/Proton-9.0")
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertEqual(spec.managed["PROTONPATH"], "/opt/Proton-9.0")

    def test_auto_proton_omits_protonpath(self) -> None:
        self.g.proton = "GE-Proton"
        patch = settings.EntryPatch(proton="")  # force auto
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertNotIn("PROTONPATH", spec.managed)

    def test_global_proton_used_when_patch_inherits(self) -> None:
        self.g.proton = "GE-Proton9-5"
        spec = command.build_launch(self.g, settings.EntryPatch(), self.exe)
        self.assertEqual(spec.managed["PROTONPATH"], "GE-Proton9-5")

    def test_gamescope_wraps_argv(self) -> None:
        self.g.gamescope = settings.GamescopeSettings(enabled=True, args=["-f", "-W", "1920"])
        spec = command.build_launch(self.g, settings.EntryPatch(), self.exe)
        self.assertEqual(
            spec.argv,
            ["gamescope", "-f", "-W", "1920", "--", "umu-run", "/games/GAME_A.exe"],
        )

    def test_patch_can_disable_gamescope(self) -> None:
        self.g.gamescope = settings.GamescopeSettings(enabled=True)
        patch = settings.EntryPatch(gamescope=False)
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertEqual(spec.argv[0], "umu-run")

    def test_patch_can_enable_gamescope(self) -> None:
        patch = settings.EntryPatch(gamescope=True, args=["-windowed"])
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertEqual(spec.argv[0], "gamescope")
        self.assertEqual(spec.argv[-3:], ["umu-run", "/games/GAME_A.exe", "-windowed"])

    def test_dedicated_prefix_uses_stored_name(self) -> None:
        patch = settings.EntryPatch(prefix_mode="dedicated", prefix_name="GAME_A")
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertTrue(spec.prefix.as_posix().endswith("Games/JustPlay/GAME_A"))

    def test_dedicated_prefix_resolves_name_when_missing(self) -> None:
        patch = settings.EntryPatch(prefix_mode="dedicated")
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertTrue(spec.prefix.as_posix().endswith("Games/JustPlay/GAME_A"))

    def test_shell_repr_is_copy_pasteable(self) -> None:
        patch = settings.EntryPatch(gameid="umu-1", store="gog")
        spec = command.build_launch(self.g, patch, self.exe)
        text = spec.shell_repr()
        self.assertIn("WINEPREFIX=", text)
        self.assertIn("GAMEID=umu-1", text)
        self.assertIn("umu-run", text)

    def test_extra_env_applied_but_entry_wins(self) -> None:
        self.g.extra_env = {"GAMEID": "from-extra", "MY_VAR": "1"}
        patch = settings.EntryPatch(gameid="umu-real")
        spec = command.build_launch(self.g, patch, self.exe)
        self.assertEqual(spec.env["GAMEID"], "umu-real")
        self.assertEqual(spec.env["MY_VAR"], "1")

    def test_shell_env_does_not_leak(self) -> None:
        os.environ["GAMEID"] = "leaky-shell-value"
        try:
            spec = command.build_launch(self.g, settings.EntryPatch(), self.exe)
            self.assertNotIn("GAMEID", spec.managed)
            self.assertNotIn("GAMEID", spec.env)
        finally:
            del os.environ["GAMEID"]


class PrefixTests(EnvIsolatedTestCase):
    def test_sanitize(self) -> None:
        self.assertEqual(prefixes.sanitize("GAME_A"), "GAME_A")
        self.assertEqual(prefixes.sanitize("My Game: Remastered!"), "My_Game_Remastered")
        self.assertEqual(prefixes.sanitize("..."), "game")

    def test_collision_gets_hash_suffix(self) -> None:
        other = Path("/elsewhere/GAME_A.exe")
        settings.save_patch(
            other,
            settings.EntryPatch(prefix_mode="dedicated", prefix_name="GAME_A"),
        )
        name = prefixes.dedicated_name(self.exe, self.g)
        self.assertNotEqual(name, "GAME_A")
        self.assertTrue(name.startswith("GAME_A-"))
        self.assertEqual(len(name), len("GAME_A-") + 6)

    def test_no_collision_keeps_plain_name(self) -> None:
        self.assertEqual(prefixes.dedicated_name(self.exe, self.g), "GAME_A")

    def test_display_tildes_home(self) -> None:
        home_prefix = Path.home() / "Games" / "JustPlay" / "global"
        self.assertEqual(prefixes.display(home_prefix), "~/Games/JustPlay/global")

    def test_patch_roundtrip(self) -> None:
        patch = settings.EntryPatch(
            prefix_mode="dedicated",
            prefix_name="GAME_A",
            gameid="umu-1",
            store="steam",
            proton="",
            gamescope=True,
            args=["-foo"],
        )
        settings.save_patch(self.exe, patch)
        self.assertTrue(settings.patch_exists(self.exe))
        loaded = settings.load_patch(self.exe)
        self.assertEqual(loaded, patch)
        # Sparse: only explicit fields are written.
        data = settings.patch_path(self.exe).read_text(encoding="utf-8")
        self.assertNotIn("null", data)


if __name__ == "__main__":
    unittest.main()
