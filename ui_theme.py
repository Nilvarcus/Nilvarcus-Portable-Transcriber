"""Shared Teleprompter visual tokens and keyboard support for the portable GUI."""

import ctypes
import sys
from pathlib import Path

# Font files bundled under assets/fonts and their PyInstaller _MEIPASS mirror.
_BUNDLED_FONT_FILES = {
    "inter": ("Inter[opsz,wght].ttf",),
    "dm_mono": ("DMMono-Regular.ttf", "DMMono-Medium.ttf"),
}

_INTER_FAMILY = "Inter"
_INTER_FALLBACK = "Segoe UI"
_DM_MONO_FAMILY = "DM Mono"
_DM_MONO_FALLBACK = "Consolas"

# Paths already handed to GDI so repeated calls stay idempotent.
_registered_font_paths = {}
# Latest registration outcome, keyed by family role plus the directory used.
FONT_REGISTRATION = {"inter": False, "dm_mono": False, "dir": None}


def _font_dir_candidates():
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "fonts")
    candidates.append(Path(__file__).resolve().parent / "assets" / "fonts")
    return candidates


def _resolve_font_dir(font_dir=None):
    if font_dir is not None:
        return Path(font_dir)
    candidates = _font_dir_candidates()
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate
        except Exception:
            continue
    return candidates[-1]


def _register_font_file(directory, filename):
    """Register one TTF privately with GDI; return True when it was accepted."""
    try:
        path = directory / filename
        if not path.is_file() or path.stat().st_size <= 0:
            return False
        absolute = str(path.resolve())
        cached = _registered_font_paths.get(absolute)
        if cached is not None:
            return cached
        if sys.platform != "win32":
            return False
        add_font = ctypes.windll.gdi32.AddFontResourceExW
        add_font.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        add_font.restype = ctypes.c_int
        registered = bool(add_font(absolute, 0x10, 0))
        _registered_font_paths[absolute] = registered
        return registered
    except Exception:
        return False


def register_bundled_fonts(font_dir=None):
    """Register bundled Inter and DM Mono fonts; return whether both families registered.

    Safe to call repeatedly: already-registered paths are reused. Missing
    assets, non-Windows platforms or GDI failures simply report False so
    callers fall back to system fonts without raising.
    """
    directory = _resolve_font_dir(font_dir)
    result = {"inter": False, "dm_mono": False, "dir": str(directory)}
    try:
        for role, filenames in _BUNDLED_FONT_FILES.items():
            for filename in filenames:
                if _register_font_file(directory, filename):
                    result[role] = True
    except Exception:
        pass
    FONT_REGISTRATION.update(result)
    return bool(result["inter"] and result["dm_mono"])


def resolve_font_families(inter_registered, dm_mono_registered):
    """Map registration flags to the display and mono family names."""
    inter_family = _INTER_FAMILY if inter_registered else _INTER_FALLBACK
    mono_family = _DM_MONO_FAMILY if dm_mono_registered else _DM_MONO_FALLBACK
    return inter_family, mono_family


def resolve_font_tokens(inter_registered, dm_mono_registered):
    """Build the Theme font role tokens for the registered families."""
    inter, mono = resolve_font_families(inter_registered, dm_mono_registered)
    return {
        "FONT_FAMILY": inter,
        "FONT_TITLE": (inter, 16, "bold"),
        "FONT_SUBTITLE": (mono, 11, "bold"),
        "FONT_SMALL": (mono, 10),
        "FONT_BUTTON": (mono, 11, "bold"),
        "FONT_BUTTON_SMALL": (mono, 10, "bold"),
        "FONT_BODY": (inter, 12),
        "FONT_ROW": (mono, 11),
        "FONT_LOG": (mono, 11),
        "FONT_TIMER": (mono, 20, "bold"),
    }


register_bundled_fonts()
_FONT_TOKENS = resolve_font_tokens(
    bool(FONT_REGISTRATION.get("inter")),
    bool(FONT_REGISTRATION.get("dm_mono")),
)


class Theme:
    # Teleprompter surfaces: pure black stage, raised strips and 1px rules.
    BG_WINDOW = "#000000"
    BG_SURFACE = "#000000"
    BG_PANEL_RAISED = "#0A0A0A"
    BG_ENTRY = "#000000"
    DIVIDER = "#262626"
    BORDER_STRONG = "#999999"

    ACCENT = "#FF2D2D"
    ACCENT_HOVER = "#FF5A5A"
    ACCENT_TINT = "#260707"
    ACCENT_LINE = "#991B1B"
    FOCUS = "#FF2D2D"
    ON_ACCENT = "#000000"

    BTN_SURFACE = "#000000"
    BTN_SURFACE_HOVER = "#141414"
    GREY = "#0A0A0A"
    GREY_HOVER = "#141414"

    GREEN = "#6EE787"
    AMBER = "#FFB000"
    RED = "#FF2D2D"
    RED_HOVER = "#FF5A5A"

    TEXT_BRIGHT = "#FFFFFF"
    TEXT_SECONDARY = "#B8B8B8"
    TEXT_DIM = "#949494"
    TEXT_DISABLED = "#5C5C5C"

    FONT_FAMILY = _FONT_TOKENS["FONT_FAMILY"]
    FONT_TITLE = _FONT_TOKENS["FONT_TITLE"]
    FONT_SUBTITLE = _FONT_TOKENS["FONT_SUBTITLE"]
    FONT_SMALL = _FONT_TOKENS["FONT_SMALL"]
    FONT_BUTTON = _FONT_TOKENS["FONT_BUTTON"]
    FONT_BUTTON_SMALL = _FONT_TOKENS["FONT_BUTTON_SMALL"]
    FONT_BODY = _FONT_TOKENS["FONT_BODY"]
    FONT_ROW = _FONT_TOKENS["FONT_ROW"]
    FONT_LOG = _FONT_TOKENS["FONT_LOG"]
    FONT_TIMER = _FONT_TOKENS["FONT_TIMER"]

    RADIUS_PANEL = 0
    RADIUS_CONTROL = 0


def attach_hover_text_color(widget, normal=Theme.TEXT_BRIGHT, hover=Theme.ON_ACCENT):
    """Swap a button label color on hover so red fills keep black readable text."""
    def state_disabled():
        try:
            return str(widget.cget("state")) == "disabled"
        except Exception:
            return False

    def on_enter(_event=None):
        if state_disabled():
            return
        try:
            widget.configure(text_color=hover)
        except Exception:
            pass

    def on_leave(_event=None):
        if state_disabled():
            return
        try:
            widget.configure(text_color=normal)
        except Exception:
            pass

    try:
        widget.bind("<Enter>", on_enter, add="+")
        widget.bind("<Leave>", on_leave, add="+")
    except Exception:
        pass


def sync_tab_text_colors(tabview):
    """Color the selected tab label black and unselected labels dim."""
    try:
        selected = tabview.get()
        buttons = tabview._segmented_button._buttons_dict
        for name, button in buttons.items():
            try:
                color = Theme.ON_ACCENT if name == selected else Theme.TEXT_DIM
                button.configure(text_color=color)
            except Exception:
                continue
    except Exception:
        pass


def keyboard_control(widget, activate=None, *, scroll=None, choose=None):
    """Give CTk composite controls a Tk tab stop and keyboard actions."""
    import tkinter as tk

    def enabled(_path):
        return int(widget.cget("state") != "disabled")

    def run(action):
        def handler(_event):
            if enabled(None):
                action()
            return "break"
        return handler

    if activate is not None or choose is not None:
        # CTk routes bind/focus to its mouse-facing children. Bind the actual
        # frame instead, so Tk traversal can skip disabled controls.
        widget.tk.call(
            widget._w, "configure", "-takefocus", widget.register(enabled),
            "-highlightthickness", 2,
            "-highlightbackground", widget._apply_appearance_mode(widget.cget("bg_color")),
            "-highlightcolor", Theme.FOCUS,
        )
    if activate is not None:
        for key in ("<Return>", "<space>"):
            tk.Misc.bind(widget, key, run(activate), add="+")
    if choose is not None:
        def step(direction):
            values = widget.cget("values")
            if values:
                value = widget.get()
                index = values.index(value) + direction if value in values else (0 if direction > 0 else -1)
                choose(values[index % len(values)])

        for key, amount in (("<Left>", -1), ("<Up>", -1), ("<Right>", 1), ("<Down>", 1)):
            tk.Misc.bind(widget, key, run(lambda delta=amount: step(delta)), add="+")

    if scroll is not None:
        def reveal(_event):
            canvas = scroll._parent_canvas
            content = canvas.bbox("all")
            if not content:
                return
            top = canvas.canvasy(widget.winfo_rooty() - canvas.winfo_rooty())
            bottom = top + widget.winfo_height()
            visible_top = canvas.canvasy(0)
            height = canvas.winfo_height()
            if top < visible_top or bottom > visible_top + height:
                goal = top if top < visible_top else bottom - height
                canvas.yview_moveto((goal - content[1]) / max(1, content[3] - content[1]))

        if activate is None and choose is None:
            widget.bind("<FocusIn>", reveal, add="+")
        else:
            tk.Misc.bind(widget, "<FocusIn>", reveal, add="+")
