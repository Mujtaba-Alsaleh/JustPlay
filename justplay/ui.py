"""tkinter dialogs: the 10 s Play/Edit popup and the per-entry Edit form.

PlayDialog phases: checking -> updating -> ready | error | stalled
  * checking/updating: buttons disabled, no countdown (timeout dropped)
  * ready: buttons enabled, fresh countdown (timeout -> Play; timeout 0 = manual)
  * stalled: blocked by another wine/umu process — warning shown, buttons
    enabled as an escape hatch, no countdown; recovers if the blocker clears
  * error: buttons enabled, no countdown, warning shown (Play still attempted)
Closing the window (X) or Esc always aborts; only the countdown launches.
"""
from __future__ import annotations

import os
import shlex
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont, messagebox, ttk

from . import command, prefixes, proton, settings, umudb
from .preflight import CHECKING_MSG, UPDATING_MSG, Preflight

# Dark palette (GitHub-dark flavoured)
BG = "#1b2027"
FIELD = "#12161c"
FG = "#e8eaed"
MUTED = "#9aa4b2"
BORDER = "#2d3540"
BTN_BG = "#2d3540"
BTN_ACT = "#3a4452"
ACCENT = "#2ea043"
ACC_ACT = "#37c251"
WARN = "#ff6b6b"
GOOD = "#4ac26b"


class NoDisplay(Exception):
    """Raised when no GUI can be created (headless session)."""


def _root() -> tk.Tk:
    try:
        return tk.Tk()
    except tk.TclError as exc:
        raise NoDisplay(str(exc)) from exc


def _apply_theme(root: tk.Tk, ui_scale: float = 1.0) -> tuple[float, dict[str, tuple]]:
    """Dark theme + HiDPI-aware sizing.

    Returns (scale, fonts): scale multiplies pixel-based paddings/widths
    (fonts already scale through `tk scaling` because they are in points).
    ui_scale is the manual config multiplier for screens where X reports a
    misleading DPI (common under XWayland).
    """
    root.configure(bg=BG)
    try:
        family = tkfont.nametofont("TkDefaultFont", root).actual("family") or "Sans"
    except tk.TclError:
        family = "Sans"
    try:
        scaling = float(root.tk.call("tk", "scaling"))
    except (tk.TclError, ValueError):
        scaling = 96.0 / 72.0
    # Tk's X11 default is dpi/72 (96 dpi -> 1.333); anything above is HiDPI.
    auto = max(1.0, min(scaling / (96.0 / 72.0), 4.0))
    factor = max(0.5, min(ui_scale, 4.0))
    scale = auto * factor

    def sz(points: float) -> int:
        return max(8, int(round(points * factor)))

    fonts: dict[str, tuple] = {
        "title": (family, sz(14), "bold"),
        "base": (family, sz(12)),
        "small": (family, sz(11)),
        "mono": ("monospace", sz(11)),
    }

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure(
        ".",
        background=BG,
        foreground=FG,
        font=fonts["base"],
        fieldbackground=FIELD,
        insertcolor=FG,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
    )
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=FG, font=fonts["base"])
    style.configure("TLabelframe", background=BG, bordercolor=BORDER, relief="groove")
    style.configure(
        "TLabelframe.Label", background=BG, foreground=MUTED, font=fonts["small"]
    )
    style.configure(
        "TButton",
        background=BTN_BG,
        foreground=FG,
        padding=(int(18 * scale), int(8 * scale)),
        font=fonts["base"],
        relief="flat",
    )
    style.map(
        "TButton",
        background=[("active", BTN_ACT), ("pressed", FIELD), ("disabled", FIELD)],
        foreground=[("disabled", MUTED)],
    )
    style.configure("Play.TButton", background=ACCENT, foreground="#ffffff")
    style.map(
        "Play.TButton",
        background=[("active", ACC_ACT), ("pressed", "#238636"), ("disabled", FIELD)],
        foreground=[("disabled", MUTED)],
    )
    style.configure(
        "TRadiobutton", background=BG, foreground=FG, font=fonts["base"], padding=2
    )
    style.map(
        "TRadiobutton",
        background=[("active", BTN_BG)],
        foreground=[("disabled", MUTED)],
    )
    style.configure(
        "TEntry",
        fieldbackground=FIELD,
        foreground=FG,
        insertcolor=FG,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=4,
        font=fonts["base"],
    )
    style.configure(
        "TCombobox",
        fieldbackground=FIELD,
        foreground=FG,
        background=BTN_BG,
        arrowcolor=FG,
        bordercolor=BORDER,
        insertcolor=FG,
        padding=4,
        font=fonts["base"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", FIELD)],
        foreground=[("readonly", FG)],
        selectbackground=[("readonly", ACCENT)],
        selectforeground=[("readonly", "#ffffff")],
        background=[("active", BTN_ACT)],
    )
    style.configure(
        "Horizontal.TProgressbar",
        background=ACCENT,
        troughcolor=FIELD,
        bordercolor=BG,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
    )
    # The combobox dropdown is a plain Tk listbox — theme it explicitly.
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.activeBackground", BTN_ACT)
    root.option_add("*TCombobox*Listbox.font", "{" + family + "} " + str(sz(12)))
    return scale, fonts


def show_error(message: str) -> None:
    try:
        root = _root()
        root.withdraw()
        messagebox.showerror("JustPlay", message, parent=root)
        root.destroy()
    except NoDisplay:
        print(f"justplay: {message}", file=sys.stderr)


def _center(root: tk.Tk) -> None:
    root.update_idletasks()
    width, height = root.winfo_width(), root.winfo_height()
    x = (root.winfo_screenwidth() - width) // 2
    y = (root.winfo_screenheight() - height) // 3
    root.geometry(f"+{max(0, x)}+{max(0, y)}")


def _wrap_width(root: tk.Tk, font_spec: tuple, chars: int = 55) -> int:
    """wraplength that fits ~`chars` average characters of the given font.

    Pixel-based wraplength goes stale on HiDPI systems where Tk renders fonts
    much larger than the nominal point size, so measure the real font instead.
    """
    try:
        avg = tkfont.Font(root=root, font=font_spec).measure("abcdefghijklmnopqrstuvwxyz") / 26.0
    except tk.TclError:
        avg = 8.0
    return max(420, min(int(avg * chars), 1800))


def _summary_rows(
    exe: Path,
    g: settings.GlobalSettings,
    patch: settings.EntryPatch,
    *,
    include_prefix: bool,
) -> list[tuple[str, str, str]]:
    """Effective launch settings as (label, value, colour) rows."""
    rows: list[tuple[str, str, str]] = []

    if include_prefix:
        mode = patch.prefix_mode or "global"
        if mode == "dedicated":
            name = patch.prefix_name or prefixes.dedicated_name(exe, g)
            what = f"Per-game — {name}"
        else:
            what = "Global — shared"
        path = prefixes.display(prefixes.dir_for(g, mode, patch.prefix_name, exe))
        rows.append(("Prefix", f"{what}   ·   {path}", FG))

    proton_value = command.effective_proton(g, patch)
    if not proton_value or proton_value == "auto":
        proton_text = "Auto — Proton Stable (umu managed)"
    elif proton_value == "GE-Proton":
        proton_text = "GE-Proton (auto-download)"
    else:
        proton_text = proton_value
    rows.append(("Proton", proton_text, FG))

    gs_on = patch.gamescope if patch.gamescope is not None else g.gamescope.enabled
    if gs_on:
        gs_text = "On — gamescope " + " ".join(g.gamescope.args)
    else:
        gs_text = "Off"
    rows.append(("Gamescope", gs_text, FG))

    if patch.gameid:
        store = f" ({patch.store})" if patch.store else ""
        rows.append(("GAMEID", f"{patch.gameid}{store} — protonfixes", GOOD))
    else:
        rows.append(("GAMEID", "none — no protonfixes fixes", MUTED))

    if patch.args:
        rows.append(
            ("Args", " ".join(shlex.quote(a) for a in patch.args), FG)
        )
    if g.timeout > 0:
        rows.append(("Timeout", f"{g.timeout}s → auto-Play", MUTED))
    else:
        rows.append(("Timeout", "Off — click Play to launch", MUTED))
    return rows


# --------------------------------------------------------------------------- #
# Play dialog
# --------------------------------------------------------------------------- #

def play_dialog(
    exe: Path,
    g: settings.GlobalSettings,
    patch: settings.EntryPatch,
    pf: Preflight | None = None,
    *,
    ready: bool = False,
) -> tuple[str, settings.EntryPatch]:
    """Show the Play/Edit popup. Returns (action, patch).

    action is "play" | "edit" | "abort". In first-launch mode (no prefix_mode
    yet) the chosen prefix + any auto-matched GAMEID are saved on Play.
    """
    first_launch = patch.prefix_mode is None
    out: dict[str, str] = {"action": "abort"}
    state: dict = {
        "ready": False,
        "error": False,
        "stalled": False,
        "closed": False,
        "countdown": g.timeout,
        "timer": None,
    }

    root = _root()
    scale, fonts = _apply_theme(root, g.ui_scale)
    root.title("JustPlay")
    root.resizable(False, False)
    # Handlers are defined later in this function; lambdas defer name lookup
    # until click time so Python doesn't reject the early reference.
    root.protocol("WM_DELETE_WINDOW", lambda: abort())
    root.bind("<Escape>", lambda _e: abort())
    root.bind("<Return>", lambda _e: on_play())

    wrap = _wrap_width(root, fonts["base"])
    frm = ttk.Frame(root, padding=int(18 * scale))
    frm.grid(row=0, column=0, sticky="nsew")

    ttk.Label(frm, text=exe.name, font=fonts["title"]).grid(
        row=0, column=0, columnspan=2, sticky="w"
    )
    ttk.Label(frm, text=str(exe.parent), font=fonts["small"], foreground=MUTED).grid(
        row=1, column=0, columnspan=2, sticky="w"
    )

    row = 2
    prefix_var: tk.StringVar | None = None
    if first_launch:
        box = ttk.LabelFrame(frm, text="First launch — choose prefix", padding=8)
        box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        row += 1
        prefix_var = tk.StringVar(value="global")
        path_lbl = ttk.Label(box, text="", font=fonts["small"], foreground=MUTED)
        path_lbl.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Radiobutton(
            box,
            text="Global — shared prefix",
            value="global",
            variable=prefix_var,
            command=lambda: _update_path(),
        ).grid(row=0, column=0, sticky="w", padx=(0, 18))
        ttk.Radiobutton(
            box,
            text="Per-game — isolated prefix",
            value="dedicated",
            variable=prefix_var,
            command=lambda: _update_path(),
        ).grid(row=0, column=1, sticky="w")

        def _update_path() -> None:
            mode = prefix_var.get()
            name = prefixes.dedicated_name(exe, g) if mode == "dedicated" else "global"
            path_lbl.config(text=prefixes.display(prefixes.dir_for(g, mode, name, exe)))

        _update_path()

    # Effective settings so the user can decide Play vs Edit at a glance.
    summary = ttk.LabelFrame(frm, text="Settings", padding=8)
    summary.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 0))
    row += 1
    summary.columnconfigure(1, weight=1)
    for index, (label, value, colour) in enumerate(
        _summary_rows(exe, g, patch, include_prefix=not first_launch)
    ):
        ttk.Label(
            summary, text=label, font=fonts["small"], foreground=MUTED
        ).grid(row=index, column=0, sticky="nw", padx=(0, 14), pady=2)
        ttk.Label(
            summary,
            text=value,
            foreground=colour,
            wraplength=wrap,
            justify="left",
        ).grid(row=index, column=1, sticky="nw", pady=2)

    status_frame = ttk.Frame(frm)
    status_frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(14, 0))
    row += 1
    progress = ttk.Progressbar(status_frame, mode="indeterminate", length=int(300 * scale))
    progress.grid(row=0, column=0, sticky="w")
    status_lbl = ttk.Label(status_frame, text=CHECKING_MSG, font=fonts["base"])
    status_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
    # Raw umu output gets its own (wrapped) line under the spinner.
    log_lbl = ttk.Label(
        frm,
        text="",
        font=fonts["mono"],
        foreground=MUTED,
        wraplength=wrap,
        justify="left",
    )
    log_lbl.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(4, 0))
    row += 1

    warn_lbl = ttk.Label(
        frm, text="", font=fonts["small"], foreground=WARN, wraplength=wrap,
        justify="left",
    )
    cd_lbl = ttk.Label(frm, text="", font=fonts["base"], foreground=MUTED)

    btns = ttk.Frame(frm)
    btns.grid(row=row, column=0, columnspan=2, sticky="e", pady=(16, 0))
    btn_edit = ttk.Button(btns, text="Edit", command=lambda: on_edit(), state="disabled")
    btn_play = ttk.Button(
        btns, text="Play", style="Play.TButton", command=lambda: on_play(),
        state="disabled",
    )
    btn_edit.grid(row=0, column=0, padx=(0, 10))
    btn_play.grid(row=0, column=1)

    # ---- state transitions ------------------------------------------------ #

    def _can_act() -> bool:
        return state["ready"] or state["error"] or state["stalled"]

    def _enable_buttons() -> None:
        btn_play.state(["!disabled"])
        btn_edit.state(["!disabled"])

    def _hide_status() -> None:
        # Hide the whole frame: removing its *children* leaves the frame's
        # requested height stuck at its mapped size (Tk quirk), producing a
        # large empty gap once the dialog becomes ready.
        progress.stop()
        status_frame.grid_remove()
        if not str(log_lbl.cget("text")):
            log_lbl.grid_remove()

    def set_ready() -> None:
        if state["ready"]:
            return
        state["ready"] = True
        state["stalled"] = False
        _hide_status()
        warn_lbl.grid_remove()
        _enable_buttons()
        cd_lbl.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        if g.timeout > 0:
            tick()
        else:
            cd_lbl.config(text="Auto-Play off — click Play when ready")

    def set_error(message: str) -> None:
        if state["error"] or state["ready"]:
            return
        state["error"] = True
        state["stalled"] = False
        _hide_status()
        warn_lbl.config(
            text=f"Setup problem — launch will be attempted anyway.\n{message}"
        )
        warn_lbl.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        _enable_buttons()

    def tick() -> None:
        if not state["ready"] or state["error"]:
            return
        remaining = state["countdown"]
        if remaining <= 0:
            on_play()
            return
        cd_lbl.config(text=f"Launching in {remaining}…")
        state["countdown"] = remaining - 1
        state["timer"] = root.after(1000, tick)

    def poll_preflight() -> None:
        if pf is None:
            set_ready()
            return
        phase, message = pf.poll()
        if phase in ("checking", "updating"):
            if state["stalled"]:
                state["stalled"] = False
                warn_lbl.grid_remove()
            status_lbl.config(
                text=CHECKING_MSG if phase == "checking" else UPDATING_MSG
            )
            if message and message not in (CHECKING_MSG, UPDATING_MSG):
                log_lbl.config(text=message)
            root.after(100, poll_preflight)
        elif phase == "stalled":
            # Blocked (another wine/umu process, or no output). Not terminal:
            # buttons become an escape hatch and polling continues so the
            # dialog recovers on its own if the blocker clears.
            if not state["stalled"]:
                state["stalled"] = True
                _enable_buttons()
            warn_lbl.config(text=message)
            warn_lbl.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))
            root.after(500, poll_preflight)
        elif phase == "ready":
            set_ready()
        else:
            set_error(message)

    # ---- actions ---------------------------------------------------------- #

    def _stop_timer() -> None:
        if state["timer"] is not None:
            try:
                root.after_cancel(state["timer"])
            except tk.TclError:
                pass
            state["timer"] = None

    def on_play() -> None:
        if state["closed"] or not _can_act():
            return
        state["closed"] = True
        _stop_timer()
        if first_launch and prefix_var is not None:
            patch.prefix_mode = prefix_var.get()
            patch.prefix_name = (
                prefixes.dedicated_name(exe, g)
                if patch.prefix_mode == "dedicated"
                else None
            )
            settings.save_patch(exe, patch)
        out["action"] = "play"
        root.destroy()

    def on_edit() -> None:
        if state["closed"] or not _can_act():
            return
        state["closed"] = True
        _stop_timer()
        out["action"] = "edit"
        root.destroy()

    def abort() -> None:
        # Esc and the window's X both cancel the launch.
        if state["closed"]:
            return
        state["closed"] = True
        _stop_timer()
        out["action"] = "abort"
        root.destroy()

    # ---- start ------------------------------------------------------------ #
    _center(root)
    if ready:
        set_ready()
    elif pf is None:
        set_ready()
    else:
        progress.start(70)
        root.after(100, poll_preflight)

    if os.environ.get("JUSTPLAY_DEBUG_LAYOUT"):
        root.update_idletasks()

        def _dump(widget: tk.Misc, depth: int = 0) -> None:
            try:
                text = str(widget.cget("text"))[:40]
            except tk.TclError:
                text = ""
            print(
                "  " * depth
                + f"{widget.winfo_class()} y={widget.winfo_y()} "
                f"h={widget.winfo_height()} mapped={widget.winfo_ismapped()} {text!r}",
                flush=True,
            )
            for child in widget.winfo_children():
                _dump(child, depth + 1)

        _dump(root)

    root.mainloop()
    return out["action"], patch


# --------------------------------------------------------------------------- #
# Edit dialog
# --------------------------------------------------------------------------- #

def edit_dialog(
    exe: Path,
    g: settings.GlobalSettings,
    patch: settings.EntryPatch,
) -> tuple[settings.EntryPatch, bool]:
    """Per-entry override form. Returns (patch, saved)."""
    new = patch.copy()
    saved = False

    root = _root()
    scale, fonts = _apply_theme(root, g.ui_scale)
    root.title(f"JustPlay — Edit {exe.name}")
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", lambda: cancel())  # defined later — defer lookup
    root.bind("<Escape>", lambda _e: cancel())

    frm = ttk.Frame(root, padding=int(18 * scale))
    frm.grid(row=0, column=0, sticky="nsew")

    ttk.Label(frm, text=exe.name, font=fonts["title"]).grid(
        row=0, column=0, columnspan=2, sticky="w"
    )

    form = ttk.Frame(frm)
    form.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
    form.columnconfigure(1, weight=1)

    ttk.Label(form, text="Find fix:").grid(row=0, column=0, sticky="w", padx=(0, 10))
    search_var = tk.StringVar(value=exe.stem)
    search_entry = ttk.Entry(form, textvariable=search_var, width=38)
    search_entry.grid(row=0, column=1, sticky="ew")

    ttk.Label(form, text="Matches:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
    results = ttk.Combobox(form, state="readonly", width=38)
    results.grid(row=1, column=1, sticky="ew", pady=(6, 0))

    ttk.Label(form, text="GAMEID:").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
    gameid_var = tk.StringVar(value=patch.gameid or "")
    ttk.Entry(form, textvariable=gameid_var, width=40).grid(
        row=2, column=1, sticky="ew", pady=(6, 0)
    )

    ttk.Label(form, text="STORE:").grid(row=3, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
    store_var = tk.StringVar(value=patch.store or "none")
    store_box = ttk.Combobox(
        form, textvariable=store_var, state="readonly", values=umudb.STORES, width=38
    )
    store_box.grid(row=3, column=1, sticky="ew", pady=(6, 0))

    ttk.Label(form, text="Proton:").grid(row=4, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
    auto_label = "Auto (Proton Stable)"
    ge_label = "GE-Proton (auto-download)"
    values = [auto_label, ge_label] + [path for _name, path in proton.discover()]
    current = patch.proton if patch.proton is not None else g.proton
    proton_var = tk.StringVar()
    if current in ("", "auto"):
        proton_var.set(auto_label)
    elif current == "GE-Proton":
        proton_var.set(ge_label)
    else:
        proton_var.set(current)
    ttk.Combobox(form, textvariable=proton_var, values=values, width=40).grid(
        row=4, column=1, sticky="ew", pady=(6, 0)
    )

    ttk.Label(form, text="Prefix:").grid(row=5, column=0, sticky="nw", padx=(0, 10), pady=(8, 0))
    prefix_frame = ttk.Frame(form)
    prefix_frame.grid(row=5, column=1, sticky="ew", pady=(8, 0))
    mode_default = patch.prefix_mode or "global"
    mode_var = tk.StringVar(value=mode_default)
    ttk.Radiobutton(
        prefix_frame, text="Global — shared", value="global", variable=mode_var,
        command=lambda: _update_prefix_path(),
    ).grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(
        prefix_frame, text="Per-game — dedicated", value="dedicated", variable=mode_var,
        command=lambda: _update_prefix_path(),
    ).grid(row=0, column=1, sticky="w", padx=(12, 0))
    prefix_path_lbl = ttk.Label(prefix_frame, text="", font=fonts["small"], foreground=MUTED)
    prefix_path_lbl.grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 0))

    def _update_prefix_path() -> None:
        mode = mode_var.get()
        name = patch.prefix_name or prefixes.dedicated_name(exe, g)
        prefix_path_lbl.config(
            text=prefixes.display(prefixes.dir_for(g, mode, name, exe))
        )

    _update_prefix_path()

    ttk.Label(form, text="Gamescope:").grid(row=6, column=0, sticky="w", padx=(0, 10), pady=(8, 0))
    gs_default = (
        "inherit" if patch.gamescope is None else ("on" if patch.gamescope else "off")
    )
    gs_var = tk.StringVar(value=gs_default)
    gs_state = "ON" if g.gamescope.enabled else "OFF"
    ttk.Radiobutton(
        form, text=f"Inherit global (currently {gs_state})",
        value="inherit", variable=gs_var,
    ).grid(row=6, column=1, sticky="w", pady=(8, 0))
    ttk.Radiobutton(form, text="Force on", value="on", variable=gs_var).grid(
        row=7, column=1, sticky="w"
    )
    ttk.Radiobutton(form, text="Force off", value="off", variable=gs_var).grid(
        row=8, column=1, sticky="w"
    )

    ttk.Label(form, text="Args:").grid(row=9, column=0, sticky="w", padx=(0, 10), pady=(8, 0))
    args_var = tk.StringVar(value=" ".join(shlex.quote(a) for a in (patch.args or [])))
    ttk.Entry(form, textvariable=args_var, width=40).grid(
        row=9, column=1, sticky="ew", pady=(8, 0)
    )

    # ---- GAMEID search ---------------------------------------------------- #
    display_to_row: dict[str, umudb.Row] = {}

    def run_search(*_args: object) -> None:
        query = search_var.get().strip()
        rows = umudb.search(query, limit=80)
        displays = [f"{r.title}  [{r.store}]  {r.umu_id}" for r in rows]
        display_to_row.clear()
        display_to_row.update(zip(displays, rows))
        results.config(values=displays)

    def on_result_selected(_event: object) -> None:
        row = display_to_row.get(results.get())
        if row is None:
            return
        gameid_var.set(row.umu_id)
        if row.store in umudb.STORES:
            store_var.set(row.store)

    search_entry.bind("<KeyRelease>", run_search)
    results.bind("<<ComboboxSelected>>", on_result_selected)
    run_search()

    # Refresh a stale DB in the background; poll for completion from the UI.
    db_state = {"done": not umudb.is_stale()}

    def refresh_db() -> None:
        umudb.fetch(force=True, timeout=3.0)
        db_state["done"] = True

    if not db_state["done"]:
        threading.Thread(target=refresh_db, daemon=True).start()

        def poll_db() -> None:
            if db_state["done"]:
                run_search()
            else:
                root.after(500, poll_db)

        root.after(500, poll_db)

    # ---- actions ----------------------------------------------------------- #

    def save() -> None:
        nonlocal saved
        gameid = gameid_var.get().strip()
        if gameid and any(c.isspace() for c in gameid):
            messagebox.showerror("JustPlay", "GAMEID must not contain spaces.", parent=root)
            return
        store = store_var.get().strip() or "none"
        if store not in umudb.STORES:
            messagebox.showerror("JustPlay", f"Unknown STORE: {store}", parent=root)
            return
        text = proton_var.get().strip()
        if text == auto_label:
            proton_value: str = ""
        elif text == ge_label:
            proton_value = "GE-Proton"
        elif not text:
            proton_value = ""
        else:
            proton_value = text
        try:
            extra_args = shlex.split(args_var.get())
        except ValueError as exc:
            messagebox.showerror("JustPlay", f"Invalid args: {exc}", parent=root)
            return

        mode = mode_var.get()
        new.prefix_mode = mode
        new.prefix_name = (
            prefixes.dedicated_name(exe, g) if mode == "dedicated" else None
        )
        new.gameid = gameid or None
        new.store = store
        new.proton = proton_value
        new.gamescope = {"inherit": None, "on": True, "off": False}[gs_var.get()]
        new.args = extra_args or None
        settings.save_patch(exe, new)
        saved = True
        root.destroy()

    def cancel() -> None:
        root.destroy()

    buttons = ttk.Frame(frm)
    buttons.grid(row=2, column=0, sticky="e", pady=(16, 0))
    ttk.Button(buttons, text="Cancel", command=cancel).grid(row=0, column=0, padx=(0, 10))
    ttk.Button(buttons, text="Save & Play", style="Play.TButton", command=save).grid(
        row=0, column=1
    )

    _center(root)
    root.mainloop()
    return (new if saved else patch), saved
