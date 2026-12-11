# JustPlay

Double-click a `.exe` on Linux → small 10-second **Play / Edit** popup → game runs
through **umu-run + Proton**. No launcher UI, no daemon, no resident memory: the
process `exec`s itself away into the game.

```
double-click game.exe
 → MIME handler → justplay launch game.exe
     1. pre-flight: umu-run "" (visible "Checking/Updating" only if runtime or
        UMU-Proton actually needs downloading — timeout dropped while waiting)
     2. Play dialog: [ Play ] [ Edit ] ⏱ timeout s  (timeout → Play, 0 = wait for
         click; X/Esc → abort)
     3. first launch also asks: Global or Per-game prefix (asked once, then saved)
     4. os.execvpe → gamescope? umu-run → Proton → game
        (JustPlay ceases to exist; zero bytes after launch)
```

## Requirements

| Dep | Required | Notes |
|---|---|---|
| Python ≥ 3.10 | yes | stdlib only, no pip packages |
| `python3-tk` | yes | dialogs — Debian: `apt install python3-tk`, Fedora: `dnf install python3-tkinter`, Arch: `pacman -S tk` |
| `umu-launcher` (`umu-run`) | yes | Arch: `pacman -S umu-launcher`, Fedora: `dnf install umu-launcher`, Nix/uv/deb: see [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher) |
| `xdg-utils` (`xdg-mime`) | yes | registers double-click handling — Arch: `pacman -S xdg-utils`, Debian: `apt install xdg-utils` (present on most desktops already) |
| `gamescope` | no | only if you enable gamescope |
| network (first run) | once | umu downloads the Steam Runtime + UMU-Proton (≈ "Proton Stable") on first launch |

## Install

```sh
git clone … && cd JustPlay
./bin/justplay doctor          # verify everything is present
./bin/justplay install         # copies to ~/.local, registers .exe handler
```

`install` detects your system's MIME type for `.exe` (usually
`application/x-ms-dos-executable`), writes `~/.local/share/applications/justplay.desktop`
and runs `xdg-mime default` — double-click now goes to JustPlay **instead of wine**.
It also creates `~/.config/justplay/config.json` with all defaults on first run
(your existing file is never overwritten).

Run without installing: `./bin/justplay launch /path/game.exe`.

## The Edit override (saved per exe, applied to future launches)

| Field | Meaning |
|---|---|
| **GAMEID** | protonfixes id — type-to-search the cached `umu-database.csv`, or enter manually. Empty = no fixes (`umu-default`) |
| **STORE** | `steam`, `egs`, `gog`, … — auto-filled when you pick a search result; protonfixes picks its fix folder from it |
| **Proton** | `Auto (Proton Stable)` = umu's auto-updated UMU-Proton · `GE-Proton` = auto-download · any installed tool (absolute path) · custom path/name |
| **Prefix** | `Global` = `~/Games/JustPlay/global` shared · `Per-game` = `~/Games/JustPlay/<GAME>` isolated |
| **Gamescope** | inherit global / force on / force off (`gamescope -f -- umu-run …`) |
| **Args** | extra arguments passed to the exe (shell-quoted) |

On the **first launch** a confident GAMEID match (normalized exe name == database
TITLE) is applied automatically and shown in green — nothing else is written until
you press Play, which also saves the Global/Per-game choice. The ask never repeats.

## Layout

```
~/.config/justplay/config.json            global settings (hand-edited)
~/.config/justplay/entries/<sha1>.json    sparse per-exe overrides
~/.cache/justplay/umu-database.csv        GAMEID table (7-day refresh)
~/Games/JustPlay/global|GAME_A|GAME_B     wine prefixes (umu owns drive_c)
```

`config.json` (all keys optional):

```json
{
  "proton": "auto",
  "gamescope": { "enabled": false, "args": ["-f"] },
  "timeout": 10,
  "extra_env": {},
  "preflight": true,
  "preflight_grace_ms": 700,
  "prefix_root": "",
  "ui_scale": 1.0
}
```

`ui_scale` enlarges the whole dialog (fonts + padding) — set `1.25`–`1.5` on
HiDPI screens where the window looks small (XWayland often reports a false
96 DPI, so JustPlay cannot auto-detect it).

`timeout` is the auto-Play countdown in seconds; set it to `0` to disable
auto-Play entirely (the dialog then waits until you click **Play**).

## Commands

```
justplay launch <exe> [-y] [--no-preflight]   dialog + launch (default handler)
justplay edit <exe>                           override editor, no launch
justplay print-command <exe>                  print env+argv, exit (debug hook)
justplay update-db                            force-refresh the GAMEID table
justplay doctor                               dependency / install health check
justplay install | uninstall                  .exe handler registration
```

`-y` skips dialog *and* pre-flight (umu handles setup silently — fastest path).
`extra_env` is a global env escape hatch; per-entry values win over it.

## Notes / troubleshooting

- **First launch is slow**: umu downloads the Steam Runtime and UMU-Proton —
  that's the long "Updating…" phase with the spinner. Later launches are quick.
- **Dialog warns "another process is using this prefix" / "no umu output"** —
  a previous umu/wine session is still alive and umu would block on it forever.
  The buttons enable immediately (Play anyway / Esc to abort) and the check
  recovers by itself once the blocker exits. Truly wedged: `pkill -f umu-run`
  (JustPlay never hangs the dialog anymore).
- **umu offline after setup**: works; umu's offline probe passes when the runtime
  is already installed.
- **Changing prefix mode later** (Edit) creates a *fresh* prefix — copy `drive_c`
  manually if you need to migrate saves.
- **Two games with the same exe name** (`setup.exe`, `game.exe`): the second one
  gets a `-hash` suffix on its prefix dir automatically.
- **Association didn't stick**: `xdg-mime query default application/x-ms-dos-executable`,
  then re-run `justplay install`; some file managers need a restart.
- **Debug a launch**: `justplay print-command game.exe` shows exactly what would run.

## Uninstall

```sh
justplay uninstall     # removes handler + ~/.local copies
```

Prefixes, config and cache are left untouched (they're your saves).
