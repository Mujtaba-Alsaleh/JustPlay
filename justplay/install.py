"""Register JustPlay as the default handler for Windows executables."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__, settings

DESKTOP_NAME = "justplay.desktop"
FALLBACK_MIME = "application/x-ms-dos-executable"
KNOWN_MIMES = (FALLBACK_MIME, "application/x-msdownload")


def _share_dir() -> Path:
    return Path.home() / ".local" / "share" / "justplay"


def _shim_target() -> Path:
    return Path.home() / ".local" / "bin" / "justplay"


def resolve_shim() -> Path | None:
    """The justplay executable this install should register.

    Prefers the source-checkout shim (parent of this package) so that
    re-running `install` from the checkout refreshes the installed copy.
    """
    repo_shim = Path(__file__).resolve().parent.parent / "bin" / "justplay"
    if repo_shim.is_file():
        return repo_shim
    on_path = shutil.which("justplay")
    if on_path:
        return Path(on_path).resolve()
    target = _shim_target()
    return target if target.is_file() else None


def _copy_to_local(shim: Path) -> Path:
    """Install (or refresh) package + shim under ~/.local so the registration
    survives moving/deleting the source checkout."""
    target_shim = _shim_target()
    package_src = Path(__file__).resolve().parent
    share = _share_dir()
    dest_pkg = share / "justplay"

    # Running from the already-installed copy: nothing to copy.
    try:
        if package_src.resolve() == dest_pkg.resolve():
            return target_shim
    except OSError:
        pass

    share.mkdir(parents=True, exist_ok=True)
    if dest_pkg.exists():
        shutil.rmtree(dest_pkg)
    shutil.copytree(
        package_src,
        dest_pkg,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    target_shim.parent.mkdir(parents=True, exist_ok=True)
    if shim.resolve() != target_shim.resolve():
        shutil.copy2(shim, target_shim)
    target_shim.chmod(0o755)
    return target_shim


def detect_mime() -> str:
    """Ask shared-mime-info what type a .exe is (magic + extension)."""
    if not shutil.which("xdg-mime"):
        return FALLBACK_MIME
    handle = tempfile.NamedTemporaryFile(suffix=".exe", delete=False)
    try:
        handle.write(b"MZ\x90\x00\x03\x00\x00\x00")
        handle.close()
        result = subprocess.run(
            ["xdg-mime", "query", "type", handle.name],
            capture_output=True,
            text=True,
            timeout=10,
        )
        mime = result.stdout.strip()
        if result.returncode == 0 and mime:
            return mime
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
    return FALLBACK_MIME


def _desktop_exec(shim: Path) -> str:
    path = str(shim)
    if any(c in path for c in ' "\t\n\\'):
        path = '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"{path} launch %f"


def _desktop_contents(shim: Path, mime: str) -> str:
    mimes = {mime, *KNOWN_MIMES}
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=JustPlay\n"
        f"Comment=Launch Windows games with Proton via umu (JustPlay {__version__})\n"
        f"Exec={_desktop_exec(shim)}\n"
        f"TryExec={shim}\n"
        "Icon=applications-games\n"
        "Terminal=false\n"
        "StartupNotify=true\n"
        "Categories=Game;\n"
        f"MimeType={';'.join(sorted(mimes))};\n"
    )


def _run(args: list[str]) -> bool:
    try:
        return subprocess.run(args, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install() -> int:
    current = resolve_shim()
    if current is None:
        print("justplay: cannot locate the justplay executable to register.")
        print("  Run this from the source checkout, or put justplay on PATH first.")
        return 1

    shim = _copy_to_local(current)
    mime = detect_mime()
    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop = apps_dir / DESKTOP_NAME
    desktop.write_text(_desktop_contents(shim, mime), encoding="utf-8")
    desktop.chmod(0o644)

    registered = []
    for candidate in sorted({mime, *KNOWN_MIMES}):
        if _run(["xdg-mime", "default", DESKTOP_NAME, candidate]):
            registered.append(candidate)

    _run(["update-desktop-database", str(apps_dir)])

    cfg, created = settings.ensure_config()
    print(f"Installed: {desktop}")
    print(f"Handler:   {shim}")
    print(f"Detected exe MIME: {mime}")
    if registered:
        print(f"Default set for: {', '.join(registered)}")
    if created:
        print(f"Config:    {cfg} (created with defaults — edit to customize)")
    else:
        print(f"Config:    {cfg} (kept your existing file)")
    print()
    print("Verify with:")
    print(f"  xdg-mime query default {mime}")
    print("Then double-click any .exe — or test now:")
    print("  justplay launch /path/to/game.exe")
    return 0


def uninstall() -> int:
    removed = False
    desktop = Path.home() / ".local" / "share" / "applications" / DESKTOP_NAME
    try:
        desktop.unlink()
        removed = True
        print(f"Removed {desktop}")
    except OSError:
        print(f"Not installed ({desktop} absent)")

    share = _share_dir()
    shim = _shim_target()
    if share.is_dir():
        shutil.rmtree(share, ignore_errors=True)
        print(f"Removed {share}")
    if shim.exists():
        try:
            shim.unlink()
            print(f"Removed {shim}")
        except OSError as exc:
            print(f"Could not remove {shim}: {exc}")

    _run(["update-desktop-database", str(Path.home() / ".local" / "share" / "applications")])
    if removed:
        print()
        print("Note: desktop environments keep the last default association;")
        print("if a .exe still opens with JustPlay, pick another app in its")
        print("right-click → Open With menu (the entry above no longer exists).")
    return 0
