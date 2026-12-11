"""umu-database.csv: fetch, cache and search protonfixes GAMEID entries.

Source: https://github.com/Open-Wine-Components/umu-database
Columns: TITLE, STORE, CODENAME, UMU_ID, NOTE
"""
from __future__ import annotations

import csv
import io
import re
import time
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import settings

CSV_URL = (
    "https://raw.githubusercontent.com/Open-Wine-Components/"
    "umu-database/main/umu-database.csv"
)
MAX_AGE_DAYS = 7
FETCH_TIMEOUT = 3.0

STORES = [
    "none",
    "amazon",
    "battlenet",
    "ea",
    "egs",
    "gog",
    "humble",
    "itchio",
    "steam",
    "ubisoft",
    "umu",
    "zoomplatform",
]

# Technical exe-name suffixes stripped before comparing against a TITLE.
_TECH_SUFFIXES = (
    "win64shipping",
    "win32shipping",
    "shipping",
    "win64",
    "win32",
    "x64",
    "x86",
    "launcher",
    "setup",
)


@dataclass(frozen=True)
class Row:
    title: str
    store: str
    codename: str
    umu_id: str
    note: str


def csv_path() -> Path:
    return settings.cache_dir() / "umu-database.csv"


def meta_path() -> Path:
    return settings.cache_dir() / "umu-database.meta.json"


def is_stale(max_age_days: int = MAX_AGE_DAYS) -> bool:
    try:
        mtime = csv_path().stat().st_mtime
    except OSError:
        return True
    return (time.time() - mtime) > max_age_days * 86400


def fetch(force: bool = False, timeout: float = FETCH_TIMEOUT) -> bool:
    """Download the CSV into the cache. Returns True on success.

    On failure any existing (possibly stale) cache is kept untouched.
    """
    if not force and not is_stale():
        return True
    request = urllib.request.Request(
        CSV_URL, headers={"User-Agent": "justplay/0.1"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
    except Exception:
        return False
    if not data or b"," not in data:
        return False
    path = csv_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def _parse(data: str) -> list[Row]:
    reader = csv.reader(io.StringIO(data))
    rows: list[Row] = []
    header: dict[str, int] | None = None
    for cells in reader:
        if not cells:
            continue
        normalized = [c.strip().lower() for c in cells]
        if header is None and "title" in normalized:
            header = {name: i for i, name in enumerate(normalized)}
            continue

        def cell(name: str, position: int) -> str:
            if header is not None:
                idx = header.get(name)
                if idx is None or idx >= len(cells):
                    return ""
                return cells[idx].strip()
            if position < len(cells):
                return cells[position].strip()
            return ""

        title = cell("title", 0)
        if not title:
            continue
        rows.append(
            Row(
                title=title,
                store=cell("store", 1),
                codename=cell("codename", 2),
                umu_id=cell("umu_id", 3),
                note=cell("note", 4),
            )
        )
    return rows


@lru_cache(maxsize=4)
def _load_rows(path_str: str, mtime_ns: int, size: int) -> tuple[Row, ...]:
    try:
        text = Path(path_str).read_text(encoding="utf-8-sig")
    except OSError:
        return ()
    return tuple(_parse(text))


def load_rows() -> list[Row]:
    path = csv_path()
    try:
        stat = path.stat()
    except OSError:
        return []
    return list(_load_rows(str(path), stat.st_mtime_ns, stat.st_size))


def clear_cache() -> None:
    _load_rows.cache_clear()


def search(query: str, limit: int = 100) -> list[Row]:
    rows = load_rows()
    q = query.strip().lower()
    if not q:
        return rows[:limit]
    return [r for r in rows if q in r.title.lower() or q in r.umu_id.lower()][:limit]


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def strip_technical(stem: str) -> str:
    value = normalize(stem)
    changed = True
    while changed and value:
        changed = False
        for token in _TECH_SUFFIXES:
            if value.endswith(token) and len(value) > len(token):
                value = value[: -len(token)]
                changed = True
    return value


def match_exe(exe: Path) -> Row | None:
    """Confident match: normalized exe stem == normalized TITLE."""
    stem = exe.stem
    exact = normalize(stem)
    stripped = strip_technical(stem)
    if not exact:
        return None
    for row in load_rows():
        title = normalize(row.title)
        if title and title in (exact, stripped):
            return row
    return None
