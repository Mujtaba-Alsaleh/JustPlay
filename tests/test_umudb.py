"""Unit tests for the umu-database CSV cache and GAMEID matching."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from justplay import settings, umudb

CSV = """\
TITLE,STORE,CODENAME,UMU_ID,NOTE
Borderlands 3,steam,397540,umu-397540,
Borderlands 3,egs,Catnip,umu-397540,
Genshin Impact,egs,41869934302e4b8cafac2d3c0e7c293d,umu-genshin,standalone
Some Game,none,none,umu-somegame,
"""


class UmuDbTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._saved_env = {
            key: os.environ.get(key)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")
        }
        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        os.environ["XDG_CACHE_HOME"] = str(base / "cache")
        cache = settings.cache_dir()
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "umu-database.csv").write_text(CSV, encoding="utf-8")
        umudb.clear_cache()

    def tearDown(self) -> None:
        umudb.clear_cache()
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def test_parse_rows(self) -> None:
        rows = umudb.load_rows()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0].title, "Borderlands 3")
        self.assertEqual(rows[0].umu_id, "umu-397540")
        self.assertEqual(rows[2].note, "standalone")

    def test_search_by_title_and_id(self) -> None:
        self.assertEqual(len(umudb.search("border")), 2)
        self.assertEqual(len(umudb.search("genshin")), 1)
        self.assertEqual(umudb.search("umu-somegame")[0].title, "Some Game")
        self.assertEqual(len(umudb.search("", limit=2)), 2)

    def test_normalize(self) -> None:
        self.assertEqual(umudb.normalize("Bor-der Lands!"), "borderlands")
        self.assertEqual(umudb.normalize("GAME_A"), "gamea")

    def test_strip_technical_suffixes(self) -> None:
        self.assertEqual(umudb.strip_technical("MyGame-Win64-Shipping"), "mygame")
        self.assertEqual(umudb.strip_technical("MyGameWin32Shipping"), "mygame")
        self.assertEqual(umudb.strip_technical("Plain"), "plain")

    def test_match_exe_confident(self) -> None:
        row = umudb.match_exe(Path("/games/Borderlands 3.exe"))
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.umu_id, "umu-397540")
        self.assertEqual(row.store, "steam")

    def test_match_exe_with_technical_suffix(self) -> None:
        row = umudb.match_exe(Path("/games/SomeGame-Win64-Shipping.exe"))
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.umu_id, "umu-somegame")

    def test_no_confident_match(self) -> None:
        self.assertIsNone(umudb.match_exe(Path("/games/TotallyDifferent.exe")))

    def test_stale_when_missing(self) -> None:
        (settings.cache_dir() / "umu-database.csv").unlink()
        umudb.clear_cache()
        self.assertTrue(umudb.is_stale())
        self.assertEqual(umudb.load_rows(), [])


if __name__ == "__main__":
    unittest.main()
