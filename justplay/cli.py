"""Command-line interface for JustPlay."""
from __future__ import annotations

import argparse
import importlib
import shutil
import sys
from pathlib import Path

from . import __version__, command, install as install_mod, launch, prefixes, preflight, settings, umudb


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="justplay",
        description="Double-click launcher for Windows games on Linux (umu-run + Proton).",
    )
    parser.add_argument("--version", action="version", version=f"justplay {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_launch = sub.add_parser("launch", help="show the Play/Edit dialog and launch an exe")
    p_launch.add_argument("exe", help="path to the Windows executable")
    p_launch.add_argument(
        "-y", "--yes", action="store_true",
        help="skip dialog and pre-flight (umu handles setup silently)",
    )
    p_launch.add_argument(
        "--no-preflight", action="store_true",
        help="skip the umu warm-up check (dialog opens immediately)",
    )

    p_edit = sub.add_parser("edit", help="open the override editor for an exe (no launch)")
    p_edit.add_argument("exe")

    p_print = sub.add_parser(
        "print-command", help="print the launch command and exit (no dialog, no exec)"
    )
    p_print.add_argument("exe")

    sub.add_parser("update-db", help="re-download the umu-database GAMEID table")
    sub.add_parser("doctor", help="check dependencies and installation health")
    sub.add_parser("install", help="register JustPlay as the .exe handler")
    sub.add_parser("uninstall", help="remove the .exe handler registration")
    return parser


def _resolve_exe(raw: str) -> Path | None:
    exe = Path(raw).expanduser()
    if not exe.is_file():
        print(f"justplay: no such file: {exe}", file=sys.stderr)
        return None
    return exe.resolve()


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_launch(args: argparse.Namespace) -> int:
    exe = _resolve_exe(args.exe)
    if exe is None:
        return 2

    g = settings.load_global()
    patch = settings.load_patch(exe)

    # First launch with no saved patch: try a confident GAMEID match from the
    # local CSV cache only (never touches the network on the launch path).
    if not settings.patch_exists(exe) and patch.prefix_mode is None:
        row = umudb.match_exe(exe)
        if row is not None:
            patch = settings.EntryPatch(gameid=row.umu_id, store=row.store or None)

    if shutil.which("umu-run") is None:
        _error_dialog(
            "umu-run not found on PATH.\n\n"
            "Install umu-launcher first:\n"
            "  Arch:   sudo pacman -S umu-launcher\n"
            "  Fedora: sudo dnf install umu-launcher\n"
            "  Nix:    nix profile install nixpkgs#umu-launcher\n"
            "  Other:  see https://github.com/Open-Wine-Components/umu-launcher\n\n"
            "Run 'justplay doctor' for a full check."
        )
        return 1

    spec = command.build_launch(g, patch, exe)
    pf: preflight.Preflight | None = None
    if g.preflight and not args.no_preflight and not args.yes:
        pf = preflight.Preflight(spec.env, grace_ms=g.preflight_grace_ms)
        pf.start()

    from . import ui  # lazy: keeps print-command/doctor headless-safe

    try:
        if args.yes:
            action, patch = "play", patch
        else:
            action, patch = ui.play_dialog(exe, g, patch, pf)
        while action == "edit":
            patch, saved = ui.edit_dialog(exe, g, patch)
            if saved:
                action = "play"
            else:
                action, patch = ui.play_dialog(exe, g, patch, pf, ready=True)
    except ui.NoDisplay as exc:
        print(f"justplay: no GUI available ({exc})", file=sys.stderr)
        print("  Use 'justplay print-command <exe>' for headless operation.", file=sys.stderr)
        return 1

    if action != "play":
        if pf is not None:
            pf.terminate()  # aborting must not leave the warm-up running
        return 0

    spec = command.build_launch(g, patch, exe)
    if pf is not None:
        pf.terminate()  # no-op when the pre-flight already finished
    prefixes.ensure_base(g)
    return launch.exec_launch(spec)


def cmd_edit(args: argparse.Namespace) -> int:
    exe = _resolve_exe(args.exe)
    if exe is None:
        return 2
    g = settings.load_global()
    patch = settings.load_patch(exe)
    from . import ui

    try:
        _patch, saved = ui.edit_dialog(exe, g, patch)
    except ui.NoDisplay as exc:
        print(f"justplay: no GUI available ({exc})", file=sys.stderr)
        return 1
    if saved:
        print(f"Saved override: {settings.patch_path(exe)}")
    else:
        print("Cancelled — no changes saved.")
    return 0


def cmd_print_command(args: argparse.Namespace) -> int:
    exe = _resolve_exe(args.exe)
    if exe is None:
        return 2
    g = settings.load_global()
    patch = settings.load_patch(exe)
    spec = command.build_launch(g, patch, exe)
    print(spec.shell_repr())
    return 0


def cmd_update_db(_args: argparse.Namespace) -> int:
    ok = umudb.fetch(force=True, timeout=20.0)
    umudb.clear_cache()
    rows = umudb.load_rows()
    if ok:
        print(f"umu-database updated: {len(rows)} entries")
        return 0
    if rows:
        print(f"update failed — keeping existing cache ({len(rows)} entries)")
        return 1
    print("update failed and no cache exists (offline?)")
    return 1


def cmd_doctor(_args: argparse.Namespace) -> int:
    failures = 0

    def check(ok: bool, label: str, hint: str = "", required: bool = True) -> None:
        nonlocal failures
        mark = "ok" if ok else ("FAIL" if required else "info")
        line = f"  [{mark:4}] {label}"
        if not ok and hint:
            line += f"\n         -> {hint}"
        print(line)
        if not ok and required:
            failures += 1

    print("JustPlay doctor")
    check(
        sys.version_info >= (3, 10),
        f"Python {sys.version.split()[0]} (need >= 3.10)",
        "install python3 from your distribution",
    )
    try:
        importlib.import_module("tkinter")
        tk_ok = True
    except ImportError:
        tk_ok = False
    check(
        tk_ok,
        "tkinter (Play/Edit dialogs)",
        "Debian/Ubuntu: sudo apt install python3-tk | "
        "Fedora: sudo dnf install python3-tkinter | Arch: sudo pacman -S tk",
    )
    umu = shutil.which("umu-run")
    check(
        umu is not None,
        f"umu-run ({umu or 'not found'})",
        "Arch: sudo pacman -S umu-launcher | Fedora: sudo dnf install umu-launcher | "
        "see umu-launcher README for uv/Nix/deb installs",
    )
    gamescope = shutil.which("gamescope")
    check(gamescope is not None, f"gamescope ({gamescope or 'not found'})",
          "optional — only needed if gamescope is enabled", required=False)
    xdg = shutil.which("xdg-mime")
    check(
        xdg is not None,
        f"xdg-mime ({xdg or 'not found'})",
        "needed to register double-click — "
        "Arch: sudo pacman -S xdg-utils | Debian: sudo apt install xdg-utils",
    )

    try:
        settings.config_dir().mkdir(parents=True, exist_ok=True)
        cfg_ok = settings.config_dir().is_dir()
    except OSError:
        cfg_ok = False
    check(cfg_ok, f"config dir writable ({settings.config_dir()})", "check permissions")

    g = settings.load_global()
    print(f"  [info] prefix root: {prefixes.display(prefixes.root(g))}")
    print(f"  [info] default proton: {g.proton or 'auto'} (Proton Stable)")
    print(f"  [info] timeout: {g.timeout}s, preflight: "
          f"{'on' if g.preflight else 'off'}")

    rows = umudb.load_rows()
    state = "fresh" if rows and not umudb.is_stale() else (
        f"stale ({len(rows)} entries)" if rows else "missing"
    )
    check(
        bool(rows),
        f"umu-database cache: {state}",
        "run: justplay update-db",
        required=False,
    )

    desktop = Path.home() / ".local" / "share" / "applications" / "justplay.desktop"
    check(desktop.is_file(), f"registered handler ({desktop})",
          "run: justplay install", required=False)

    if failures:
        print(f"\n{failures} required check(s) failed.")
        return 1
    print("\nAll required checks passed.")
    return 0


def _error_dialog(message: str) -> None:
    try:
        from . import ui
    except ImportError:
        print(f"justplay: {message}", file=sys.stderr)
        return
    ui.show_error(message)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0
    try:
        if args.cmd == "launch":
            return cmd_launch(args)
        if args.cmd == "edit":
            return cmd_edit(args)
        if args.cmd == "print-command":
            return cmd_print_command(args)
        if args.cmd == "update-db":
            return cmd_update_db(args)
        if args.cmd == "doctor":
            return cmd_doctor(args)
        if args.cmd == "install":
            return install_mod.install()
        if args.cmd == "uninstall":
            return install_mod.uninstall()
    except KeyboardInterrupt:
        return 130
    parser.error(f"unknown command: {args.cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
