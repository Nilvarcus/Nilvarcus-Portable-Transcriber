#!/usr/bin/env python3
"""
Portable WAV/Media Transcriber — CustomTkinter GUI

Paste/browse a folder, transcribe its WAVs/videos in place with an overall
progress bar. Reuses transcribe_wav.py engine.

A slate-based dark interface groups Record, Library, and Batch workflows;
shared visual tokens live in ui_theme.py.

Video containers (.mp4/.mov/.mkv/.webm) are supported — the engine
extracts the chosen audio track via ffmpeg (-map 0:a:N). The "Audio track"
dropdown defaults to Stream 3 ("Track 4" VO convention) and is populated by
probing the first video in the folder. Model toggle: Large-v3 (best quality)
or Turbo (fast). Optional Prompt entry supplies a per-run content hint that is
appended to the built-in content-neutral style anchor (compose_prompt).

Live progress: engine output streams into the log line-by-line as printed,
and the bar/counter advance within each file (percent of audio transcribed,
audio time done/total, ETA extrapolated from elapsed wall clock).

exe is self-bootstrapping — first run auto-downloads portable ffmpeg (~80MB)
to .tools beside the exe and reuses it. Models are cached to HF cache on
first transcription and reused (large-v3 ~3GB, turbo ~1.6GB).

PyInstaller frozen detection: SCRIPT_DIR is sys.executable dir when frozen,
otherwise the .pyw dir.
"""
import os
import sys
import time
import threading
import queue
import subprocess
import shutil
import urllib.request
import zipfile
import io
import contextlib

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--orukeet-worker":
    from orukeet_backend import worker_main
    sys.exit(worker_main(sys.argv[2:]))
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--cohere-worker":
    from cohere_backend import worker_main
    sys.exit(worker_main(sys.argv[2:]))


def get_app_dir() -> str:
    """Return folder that should hold .tools / .venv beside the app."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    else:
        return os.path.dirname(os.path.abspath(__file__))


SCRIPT_DIR = get_app_dir()
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

_tools_early = os.path.join(SCRIPT_DIR, ".tools")
if os.path.isdir(_tools_early) and _tools_early not in os.environ.get("PATH", ""):
    os.environ["PATH"] = _tools_early + os.pathsep + os.environ.get("PATH", "")

if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
from record_ui import RecordMixin
from ui_theme import Theme, keyboard_control, sync_tab_text_colors

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")

try:
    import transcribe_wav  # noqa: F401
    ENGINE_AVAILABLE = True
    ENGINE_ERROR = ""
except Exception as e:
    ENGINE_AVAILABLE = False
    ENGINE_ERROR = str(e)

MEDIA_EXTS = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac",
              ".mp4", ".mov", ".mkv", ".webm")
# Native worker engines (keep in sync with transcribe_wav.NATIVE_MODELS); the
# GUI needs this before/without the engine import succeeding.
NATIVE_MODELS = ("orukeet", "cohere-nano")
NATIVE_LABELS = {"orukeet": "Orukeet", "cohere-nano": "Cohere Nano"}
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm")
DEFAULT_TRACK_ORDINAL = 3
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"


class QueueWriter:
    """
    Line-buffered, file-like sink for redirect_stdout/redirect_stderr.
    Enqueues complete lines to the GUI queue the moment they arrive (live log
    during transcription) and records them for post-hoc scanning (FAILED
    error-line extraction). Pure-whitespace lines are dropped; stray carriage
    returns are stripped so tqdm-style overwrites cannot garble the log.
    """

    def __init__(self, q, lines=None):
        self._q = q
        self.lines = lines if lines is not None else []
        self._pending = ""

    def write(self, text):
        if not text:
            return 0
        self._pending += text
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            self._emit(line)
        return len(text)

    def flush(self):
        if self._pending:
            line, self._pending = self._pending, ""
            self._emit(line)

    def _emit(self, line):
        # A carriage return overwrites the line in place (tqdm-style), so the
        # final visible content is the last non-empty CR-segment. Plain CRLF
        # endings are unaffected (their content precedes the only \r).
        parts = [p for p in line.split("\r") if p.strip()]
        clean = parts[-1].rstrip() if parts else ""
        if clean:
            self.lines.append(clean)
            self._q.put(("log", clean))


def normalize_folder(path_str: str) -> str:
    if not path_str:
        return ""
    s = path_str.strip().strip('"').strip("'").strip()
    if not s:
        return ""
    s = os.path.expanduser(s)
    try:
        s = os.path.abspath(s)
    except Exception:
        pass
    return s


def check_bootstrap(script_dir: str, model_name="large-v3"):
    if model_name in NATIVE_MODELS:
        label = NATIVE_LABELS.get(model_name, model_name)
        try:
            import numpy  # noqa: F401
            import av  # noqa: F401
        except ImportError as e:
            return False, f"{label} requires numpy and av in the current Python: {e}"
        return True, ""
    if getattr(sys, 'frozen', False):
        if not ENGINE_AVAILABLE:
            return False, (
                f"Bundled engine missing: {ENGINE_ERROR}\n\n"
                "The exe was built without dependencies. Rebuild with:\n"
                "  .venv\\Scripts\\pyinstaller Transcribe_GUI.spec"
            )
        return True, ""
    venv_py = os.path.join(script_dir, ".venv", "Scripts", "python.exe")
    try:
        import faster_whisper  # noqa: F401
        has_current = True
    except Exception:
        has_current = False
    if not has_current and not os.path.isfile(venv_py):
        return False, (
            "Setup not complete — .venv not found and faster_whisper not installed in this Python.\n\n"
            "The GUI will try to create .venv and install dependencies automatically when you\n"
            "click Transcribe. Or double-click Transcribe_WAVs.bat once, then relaunch the GUI.\n"
            "Requires internet and Python 3.10+."
        )
    if not has_current:
        try:
            r = subprocess.run(
                [venv_py, "-c", "import faster_whisper"],
                capture_output=True, timeout=10,
            )
            if r.returncode != 0:
                return False, (
                    "Setup not complete — Python dependencies not installed in .venv.\n\n"
                    "The GUI will try to install them automatically on Transcribe, or run:\n"
                    "  Transcribe_WAVs.bat\n"
                    "once, then relaunch."
                )
        except Exception as e:
            return False, f"Could not probe .venv Python: {e}"
    return True, ""


def ensure_ffmpeg(script_dir: str, log_fn=None, status_fn=None):
    def _log(m):
        if log_fn:
            log_fn(m)
        else:
            try:
                print(m)
            except Exception:
                pass
    def _status(m):
        if status_fn:
            status_fn(m)
    if shutil.which("ffmpeg") is not None:
        _log("Found ffmpeg on PATH.")
        return True
    tools_dir = os.path.join(script_dir, ".tools")
    ffmpeg_exe = os.path.join(tools_dir, "ffmpeg.exe")
    ffprobe_exe = os.path.join(tools_dir, "ffprobe.exe")
    if os.path.isfile(ffmpeg_exe):
        if tools_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = tools_dir + os.pathsep + os.environ.get("PATH", "")
        _log(f"Found portable ffmpeg in {tools_dir}")
        return True
    os.makedirs(tools_dir, exist_ok=True)
    zip_path = os.path.join(tools_dir, "ffmpeg.zip")
    _log("ffmpeg not found — downloading portable build (~80MB, one time)...")
    _status("Downloading ffmpeg (~80MB)...")
    extract_dir = None
    try:
        def _download_with_progress(url, dest, chunk=1024*256):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
                total = resp.getheader("Content-Length")
                total = int(total) if total and total.isdigit() else 0
                done = 0
                last_pct = -1
                while True:
                    data = resp.read(chunk)
                    if not data:
                        break
                    out.write(data)
                    done += len(data)
                    if total:
                        pct = int(done * 100 / total)
                        if pct != last_pct and pct % 10 == 0:
                            _log(f"  ffmpeg download {pct}% ({done//1048576}MB / {total//1048576}MB)")
                            last_pct = pct
                _log(f"  ffmpeg download complete ({done//1048576}MB)")
        _download_with_progress(FFMPEG_URL, zip_path)
        if os.path.getsize(zip_path) < 1_000_000:
            with open(zip_path, "rb") as f:
                head = f.read(500)
            if b"<html" in head.lower() or b"not found" in head.lower():
                raise RuntimeError("Download returned HTML error page — check internet / GitHub availability.")
        _log("Extracting ffmpeg...")
        _status("Extracting ffmpeg...")
        import tempfile
        extract_dir = tempfile.mkdtemp(prefix="ffmpeg-extract-", dir=tools_dir)
        with zipfile.ZipFile(zip_path, "r") as z:
            z.extractall(extract_dir)
        import pathlib
        found_ffmpeg = None
        found_probe = None
        for p in pathlib.Path(extract_dir).rglob("ffmpeg.exe"):
            if p.parent == pathlib.Path(tools_dir):
                found_ffmpeg = p
                break
            found_ffmpeg = p
            break
        for p in pathlib.Path(extract_dir).rglob("ffprobe.exe"):
            if p.parent == pathlib.Path(tools_dir):
                found_probe = p
                break
            found_probe = p
            break
        if found_ffmpeg and str(found_ffmpeg) != ffmpeg_exe:
            shutil.copy2(str(found_ffmpeg), ffmpeg_exe)
        if found_probe and str(found_probe) != ffprobe_exe:
            shutil.copy2(str(found_probe), ffprobe_exe)
        try:
            os.remove(zip_path)
        except Exception:
            pass
        shutil.rmtree(extract_dir, ignore_errors=True)
        if not os.path.isfile(ffmpeg_exe):
            raise RuntimeError("ffmpeg.exe missing after extraction")
        if tools_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = tools_dir + os.pathsep + os.environ.get("PATH", "")
        _log(f"ffmpeg installed to {ffmpeg_exe}")
        _status("ffmpeg ready")
        return True
    except Exception as e:
        _log(f"ERROR: ffmpeg download/setup failed: {e}")
        import traceback as _tb
        _log(_tb.format_exc().strip())
        try:
            if os.path.exists(zip_path):
                os.remove(zip_path)
        except Exception:
            pass
        _status("ffmpeg download failed")
        return False
    finally:
        if extract_dir:
            shutil.rmtree(extract_dir, ignore_errors=True)


def ensure_source_deps(script_dir: str, log_fn=None, status_fn=None):
    if getattr(sys, 'frozen', False):
        return True
    def _log(m):
        if log_fn:
            log_fn(m)
        else:
            try:
                print(m)
            except Exception:
                pass
    def _status(m):
        if status_fn:
            status_fn(m)
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        pass
    venv_py = os.path.join(script_dir, ".venv", "Scripts", "python.exe")
    venv_pip = os.path.join(script_dir, ".venv", "Scripts", "pip.exe")
    if not os.path.isfile(venv_py):
        _log("Creating virtual environment in .venv ...")
        _status("Creating .venv...")
        try:
            subprocess.run([sys.executable, "-m", "venv", os.path.join(script_dir, ".venv")], check=True)
            _log("Upgrading pip...")
            subprocess.run([venv_py, "-m", "pip", "install", "--upgrade", "pip", "--quiet", "--disable-pip-version-check"], timeout=120)
        except Exception as e:
            _log(f"Failed to create .venv with {sys.executable}: {e}")
            _log("Trying pip install into current Python instead...")
            venv_py = None
            venv_pip = None
    pip_targets = []
    if venv_pip and os.path.isfile(venv_pip):
        pip_targets.append((venv_pip, venv_py))
    pip_targets.append((f"{sys.executable} -m pip", sys.executable))
    for pip_cmd, py_exe in pip_targets:
        _log(f"Installing faster-whisper stack via {pip_cmd} ...")
        _status("Installing dependencies (1-2 min, first run only)...")
        try:
            if " -m pip" in pip_cmd:
                cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "faster-whisper", "soundfile", "av", "numpy", "customtkinter", "sounddevice", "--quiet", "--disable-pip-version-check"]
            else:
                cmd = [venv_pip, "install", "--upgrade", "faster-whisper", "soundfile", "av", "numpy", "customtkinter", "sounddevice", "--quiet", "--disable-pip-version-check"]
            subprocess.run(cmd, check=True, timeout=300)
            _log("Dependencies installed.")
            if py_exe == sys.executable:
                try:
                    import importlib
                    importlib.invalidate_caches()
                    import faster_whisper  # noqa: F401
                    return True
                except Exception as e:
                    _log(f"Installed but still cannot import in current Python: {e}")
                    _log("Restart the GUI to pick up new packages, or run Transcribe_WAVs.bat.")
                    return False
            else:
                _log("Installed into .venv — restart GUI or run Transcribe_WAVs.bat to use venv Python, or wait for pip install into current Python.")
                continue
        except Exception as e:
            _log(f"pip install failed with {pip_cmd}: {e}")
            continue
    _log("Could not install dependencies automatically. Try manually:")
    _log("  .venv\\Scripts\\pip install faster-whisper soundfile av numpy customtkinter")
    _log("or: python -m pip install faster-whisper soundfile av numpy customtkinter")
    return False


# ---------------------------------------------------------------------------
# GUI — modern dark shell
# ---------------------------------------------------------------------------

class App(RecordMixin, ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Portable WAV/Media Transcriber")
        self.geometry("820x620")
        self.minsize(620, 440)
        self.configure(fg_color=Theme.BG_WINDOW)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        try:
            self.iconbitmap(default="")
        except Exception:
            pass

        self.folder_var = tk.StringVar(value="")
        self.vtt_var = tk.BooleanVar(value=False)
        self.model_var = tk.StringVar(value="large-v3")
        self.device_var = tk.StringVar(value="Auto")
        self._batch_running = False
        self.prompt_var = tk.StringVar(value="")
        self._track_choices: list[tuple[str, int | None]] = [("Auto — container default", None)]
        self.track_var = tk.StringVar(value=self._track_choices[0][0])
        self.status_var = tk.StringVar(value="")
        self.counter_var = tk.StringVar(value="")
        self._track_source = ""
        self._track_selected = False
        self._track_folder = ""
        self._track_has_video = False
        self._folder_valid = False
        self._preferences_ready = False
        self._preferences_dirty = False
        self._preferences_save_failed = False
        self._prompt_save_after = None
        self._batch_inputs_locked = False
        self.settings_window = None
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self._active_model = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.msg_queue: queue.Queue = queue.Queue()
        self.total = 0
        self._file_p = 0.0   # live intra-file fraction, reset at file boundaries

        self._app_dir = SCRIPT_DIR
        self._app_data_dir = os.path.join(SCRIPT_DIR, 'app-data')
        self._build_ui()
        self._init_record_ui()
        # Batch variables are hydrated by RecordMixin before persistence traces
        # are installed, so startup never rewrites settings.json.
        self._preferences_ready = True
        self._install_batch_preference_traces()
        self._apply_batch_input_state(bool(self._batch_running or self._mic_busy))
        self._poll_queue()

        try:
            if any(f.lower().endswith(MEDIA_EXTS) for f in os.listdir(SCRIPT_DIR)):
                self.folder_var.set(SCRIPT_DIR)
                self._on_folder_change()
        except Exception:
            pass
        if not ENGINE_AVAILABLE:
            self._log(f"Engine import failed: {ENGINE_ERROR}")
            self._log("Click Transcribe to auto-install dependencies, or run Transcribe_WAVs.bat once.")

    # -- layout -------------------------------------------------------------

    def _build_ui(self):
        self._create_header()
        self.tabview = ctk.CTkTabview(
            self,
            fg_color=Theme.BG_WINDOW,
            anchor="nw",
            segmented_button_fg_color=Theme.BG_SURFACE,
            segmented_button_selected_color=Theme.ACCENT,
            segmented_button_selected_hover_color=Theme.ACCENT_HOVER,
            segmented_button_unselected_color=Theme.BG_SURFACE,
            segmented_button_unselected_hover_color=Theme.BG_PANEL_RAISED,
            text_color=Theme.TEXT_DIM,
            corner_radius=0,
            command=lambda: sync_tab_text_colors(self.tabview),
        )
        self.tabview.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="nsew")
        self.record_tab = self.tabview.add("Record")
        self.library_tab = self.tabview.add("Library")
        self.batch_tab = self.tabview.add("Batch")
        for tab in (self.record_tab, self.library_tab, self.batch_tab):
            tab.configure(fg_color=Theme.BG_WINDOW, corner_radius=0)
        self.tabview.set("Record")
        sync_tab_text_colors(self.tabview)
        self.batch_tab.grid_columnconfigure(0, weight=1)
        self.batch_tab.grid_rowconfigure(0, weight=0)
        self.batch_tab.grid_rowconfigure(1, weight=1)
        self._create_controls()
        self._create_main()
        for button in self.tabview._segmented_button._buttons_dict.values():
            keyboard_control(button, button.invoke)
        for button in (self.settings_button, self.transcribe_btn):
            keyboard_control(button, button.invoke)
        for button in (self.browse_btn, self.open_btn):
            keyboard_control(button, button.invoke, scroll=self.options_scroll)
        for menu in (self.track_combo, self.model_combo, self.device_combo):
            keyboard_control(menu, menu._clicked, scroll=self.options_scroll, choose=menu._dropdown_callback)
        keyboard_control(self.vtt_cb, self.vtt_cb.toggle, scroll=self.options_scroll)
        for entry in (self.entry, self.prompt_entry):
            keyboard_control(entry, scroll=self.options_scroll)
        self.bind("<Configure>", self._resize_batch_regions, add="+")

    def _create_header(self):
        header = ctk.CTkFrame(
            self, fg_color=Theme.BG_SURFACE, corner_radius=0,
            border_width=1, border_color=Theme.DIVIDER,
        )
        header.grid(row=0, column=0, padx=12, pady=(12, 6), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Portable WAV/Media Transcriber",
            font=Theme.FONT_TITLE,
            text_color=Theme.TEXT_BRIGHT,
            anchor="w",
        ).grid(row=0, column=0, padx=(14, 8), pady=9, sticky="w")

        self.settings_button = ctk.CTkButton(
            header, text="Settings", width=86, height=30,
            font=Theme.FONT_BUTTON,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL, command=self._open_settings,
        )
        self.settings_button.grid(row=0, column=1, padx=(0, 10), pady=8)

    @staticmethod
    def _section(parent, title):
        section = ctk.CTkFrame(
            parent, fg_color=Theme.BG_SURFACE, border_width=1,
            border_color=Theme.DIVIDER, corner_radius=Theme.RADIUS_PANEL,
        )
        ctk.CTkFrame(
            section, height=2, fg_color=Theme.TEXT_BRIGHT, corner_radius=0,
        ).grid(row=0, column=0, columnspan=4, sticky="ew")
        ctk.CTkLabel(
            section, text=title, height=22, font=Theme.FONT_SUBTITLE,
            text_color=Theme.TEXT_BRIGHT, anchor="w",
        ).grid(row=1, column=0, columnspan=4, padx=12, pady=(8, 4), sticky="w")
        return section

    def _create_controls(self):
        # CTk's scrollbar requests 200 px even when its canvas is shorter.
        # Constrain the entire scroller so the log still fits at minimum size.
        self.options_region = ctk.CTkFrame(
            self.batch_tab, height=132, fg_color="transparent", corner_radius=0,
        )
        self.options_region.grid(row=0, column=0, padx=4, pady=(0, 5), sticky="ew")
        self.options_region.grid_propagate(False)
        self.options_region.grid_rowconfigure(0, weight=1)
        self.options_region.grid_columnconfigure(0, weight=1)
        self.options_scroll = ctk.CTkScrollableFrame(
            self.options_region, fg_color="transparent", corner_radius=0,
            scrollbar_fg_color=Theme.BG_WINDOW,
            scrollbar_button_color=Theme.DIVIDER,
            scrollbar_button_hover_color=Theme.BORDER_STRONG,
        )
        self.options_scroll.grid(row=0, column=0, sticky="nsew")
        self.options_scroll.grid_columnconfigure(0, weight=1)

        source = self._section(self.options_scroll, "Source")
        source.grid(row=0, column=0, padx=2, pady=(2, 6), sticky="ew")
        source.grid_columnconfigure(1, weight=1)
        source.grid_columnconfigure(3, weight=0)

        ctk.CTkLabel(
            source, text="Folder", font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor="w",
        ).grid(row=2, column=0, padx=(12, 6), pady=4, sticky="w")
        self.entry = ctk.CTkEntry(
            source, textvariable=self.folder_var,
            placeholder_text="Paste a folder path or browse",
            font=Theme.FONT_BODY, height=30,
            fg_color=Theme.BG_ENTRY, border_color=Theme.DIVIDER,
            border_width=1, corner_radius=0,
            placeholder_text_color=Theme.TEXT_DIM,
            text_color=Theme.TEXT_BRIGHT,
        )
        self.entry.grid(row=2, column=1, sticky="ew", pady=4)
        self.entry.bind("<KeyRelease>", self._on_folder_change)
        self.entry.bind("<FocusOut>", self._on_folder_change)

        self.browse_btn = ctk.CTkButton(
            source, text="Browse…", width=78, height=30,
            font=Theme.FONT_BUTTON, fg_color=Theme.BTN_SURFACE,
            hover_color=Theme.BTN_SURFACE_HOVER, text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
            command=self._browse,
        )
        self.browse_btn.grid(row=2, column=2, padx=(7, 5), pady=4)
        self.open_btn = ctk.CTkButton(
            source, text="Open folder", width=98, height=30,
            font=Theme.FONT_BUTTON, fg_color=Theme.BTN_SURFACE,
            hover_color=Theme.BTN_SURFACE_HOVER, text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
            command=self._open_folder, state="disabled",
        )
        self.open_btn.grid(row=2, column=3, padx=(0, 12), pady=4)

        ctk.CTkLabel(
            source, text="Audio track", font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor="w",
        ).grid(row=3, column=0, padx=(12, 6), pady=4, sticky="w")
        self.track_combo = ctk.CTkOptionMenu(
            source, variable=self.track_var,
            values=[choice[0] for choice in self._track_choices],
            font=Theme.FONT_BODY, height=30, width=310, anchor="w",
            dynamic_resizing=False,
            fg_color=Theme.BG_ENTRY, button_color=Theme.GREY,
            button_hover_color=Theme.GREY_HOVER, text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            dropdown_fg_color=Theme.BG_SURFACE,
            dropdown_hover_color=Theme.BG_PANEL_RAISED,
            dropdown_text_color=Theme.TEXT_BRIGHT,
            corner_radius=0,
            command=self._on_track_pick,
        )
        self.track_combo.grid(row=3, column=1, columnspan=3, padx=(0, 12), pady=4, sticky="ew")
        self.track_info = ctk.CTkLabel(
            source, text="Choose a folder to inspect video audio tracks.", height=18,
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM,
            anchor="w", justify="left", wraplength=480,
        )
        self.track_info.grid(row=4, column=0, columnspan=4, padx=12, pady=(0, 8), sticky="ew")

        options = self._section(self.options_scroll, "Transcription options")
        options.grid(row=1, column=0, padx=2, pady=(0, 6), sticky="ew")
        options.grid_columnconfigure(1, weight=1)
        options.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            options, text="Model", font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor="w",
        ).grid(row=2, column=0, padx=(12, 6), pady=4, sticky="w")
        self.model_display_var = tk.StringVar(value="Large-v3")
        self.model_combo = ctk.CTkOptionMenu(
            options, variable=self.model_display_var,
            values=["Large-v3", "Turbo", "Orukeet", "Cohere Nano"],
            font=Theme.FONT_BODY, height=30, width=150,
            fg_color=Theme.BG_ENTRY, button_color=Theme.GREY,
            button_hover_color=Theme.GREY_HOVER, text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            dropdown_fg_color=Theme.BG_SURFACE,
            dropdown_hover_color=Theme.BG_PANEL_RAISED,
            dropdown_text_color=Theme.TEXT_BRIGHT,
            corner_radius=0,
            command=self._on_model_pick,
        )
        self.model_combo.grid(row=2, column=1, padx=(0, 12), pady=4, sticky="w")

        ctk.CTkLabel(
            options, text="Device", font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor="w",
        ).grid(row=2, column=2, padx=(4, 6), pady=4, sticky="w")
        self.device_combo = ctk.CTkOptionMenu(
            options, variable=self.device_var,
            values=["Auto", "NVIDIA GPU", "CPU"],
            font=Theme.FONT_BODY, height=30, width=128,
            fg_color=Theme.BG_ENTRY, button_color=Theme.GREY,
            button_hover_color=Theme.GREY_HOVER, text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            dropdown_fg_color=Theme.BG_SURFACE,
            dropdown_hover_color=Theme.BG_PANEL_RAISED,
            dropdown_text_color=Theme.TEXT_BRIGHT,
            corner_radius=0,
        )
        self.device_combo.grid(row=2, column=3, padx=(0, 12), pady=4, sticky="w")
        self.device_note = ctk.CTkLabel(
            options, text="Used by Orukeet/Cohere and Record. Whisper picks compute automatically.", height=18,
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM, anchor="w",
        )
        self.device_note.grid(row=3, column=1, columnspan=3, padx=(0, 12), pady=(0, 3), sticky="w")

        ctk.CTkLabel(
            options, text="Prompt hint", font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor="w",
        ).grid(row=4, column=0, padx=(12, 6), pady=4, sticky="w")
        self.prompt_entry = ctk.CTkEntry(
            options, textvariable=self.prompt_var,
            placeholder_text="Optional content hint for Whisper models",
            font=Theme.FONT_BODY, height=30,
            fg_color=Theme.BG_ENTRY, border_color=Theme.DIVIDER,
            border_width=1, corner_radius=0,
            placeholder_text_color=Theme.TEXT_DIM,
            text_color=Theme.TEXT_BRIGHT,
        )
        self.prompt_entry.grid(row=4, column=1, columnspan=3, padx=(0, 12), pady=4, sticky="ew")
        self.prompt_entry.bind("<Return>", self._on_prompt_commit)
        self.prompt_entry.bind("<FocusOut>", lambda _event: self._flush_prompt_settings())

        self.vtt_cb = ctk.CTkCheckBox(
            options, text="Also write .vtt", variable=self.vtt_var,
            font=Theme.FONT_BODY, text_color=Theme.TEXT_SECONDARY,
            fg_color=Theme.ACCENT, hover_color=Theme.ACCENT_HOVER,
            border_color=Theme.BORDER_STRONG, border_width=1,
            checkbox_width=17, checkbox_height=17, corner_radius=0,
            checkmark_color=Theme.ON_ACCENT,
        )
        self.vtt_cb.grid(row=5, column=1, columnspan=3, padx=(0, 12), pady=(3, 4), sticky="w")

    def _create_main(self):
        self.main_frame = ctk.CTkFrame(
            self.batch_tab, fg_color=Theme.BG_SURFACE,
            border_width=1, border_color=Theme.DIVIDER,
            corner_radius=Theme.RADIUS_PANEL,
        )
        self.main_frame.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="nsew")
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_rowconfigure(6, weight=1)
        ctk.CTkFrame(
            self.main_frame, height=2, fg_color=Theme.TEXT_BRIGHT, corner_radius=0,
        ).grid(row=0, column=0, sticky="ew")

        toolbar = ctk.CTkFrame(self.main_frame, fg_color="transparent", corner_radius=0)
        toolbar.grid(row=1, column=0, padx=10, pady=(8, 5), sticky="ew")
        toolbar.grid_columnconfigure(1, weight=1)
        self.transcribe_btn = ctk.CTkButton(
            toolbar, text="Transcribe", width=140, height=32,
            font=Theme.FONT_BUTTON, fg_color=Theme.TEXT_BRIGHT,
            hover_color=Theme.ACCENT, text_color=Theme.ON_ACCENT,
            border_width=1, border_color=Theme.TEXT_BRIGHT,
            corner_radius=0, command=self._on_transcribe,
        )
        self.transcribe_btn.grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.toolbar_status = ctk.CTkLabel(
            toolbar, textvariable=self.status_var,
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM,
            anchor="w", wraplength=360, justify="left",
        )
        self.toolbar_status.grid(row=0, column=1, sticky="ew")
        self.preferences_status_wrap = ctk.CTkFrame(
            self.main_frame, fg_color="transparent", corner_radius=0,
        )
        self.preferences_status_wrap.grid(row=2, column=0, padx=10, pady=(0, 3), sticky="ew")
        self.preferences_status_wrap.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(
            self.preferences_status_wrap, width=2, fg_color=Theme.RED, corner_radius=0,
        ).grid(row=0, column=0, sticky="ns")
        self.preferences_status = ctk.CTkLabel(
            self.preferences_status_wrap, text="", font=Theme.FONT_SMALL,
            text_color=Theme.RED, anchor="w", justify="left", wraplength=480,
        )
        self.preferences_status.grid(row=0, column=1, padx=(8, 0), sticky="ew")
        self.preferences_status_wrap.grid_remove()

        self.progress = ctk.CTkProgressBar(
            self.main_frame, height=10, corner_radius=0,
            fg_color=Theme.BG_ENTRY, progress_color=Theme.ACCENT,
            border_width=1, border_color=Theme.DIVIDER,
        )
        self.progress.grid(row=3, column=0, padx=10, pady=(0, 3), sticky="ew")
        self.progress.set(0)
        self.counter_label = ctk.CTkLabel(
            self.main_frame, textvariable=self.counter_var, height=18,
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM, anchor="w",
            justify="left", wraplength=548,
        )
        self.counter_label.grid(row=4, column=0, padx=10, pady=(0, 3), sticky="w")
        ctk.CTkLabel(
            self.main_frame, text="Activity log", height=22, font=Theme.FONT_SUBTITLE,
            text_color=Theme.TEXT_SECONDARY, anchor="w",
        ).grid(row=5, column=0, padx=10, pady=(2, 3), sticky="w")
        self.log = ctk.CTkTextbox(
            self.main_frame, height=100, fg_color=Theme.BG_ENTRY,
            corner_radius=0, font=Theme.FONT_LOG,
            text_color=Theme.TEXT_SECONDARY, wrap="word",
            border_width=1, border_color=Theme.DIVIDER,
            scrollbar_button_color=Theme.DIVIDER,
            scrollbar_button_hover_color=Theme.BORDER_STRONG,
        )
        self.log.grid(row=6, column=0, padx=10, pady=(0, 10), sticky="nsew")
        self.log.configure(state="disabled")

    def _resize_batch_regions(self, event):
        if event.widget is not self:
            return
        if not hasattr(self, "options_scroll"):
            return
        # At minimum size, reserve enough height for Transcribe, progress, and
        # a usable log. Larger windows give the independently scrollable
        # options area more room without moving the run controls off-screen.
        window_height = self.options_region._reverse_widget_scaling(event.height)
        window_width = self.options_region._reverse_widget_scaling(event.width)
        self.options_region.configure(height=max(110, min(326, int((window_height - 440) * 1.07 + 132))))
        body_wrap = max(260, min(560, int(window_width - 240)))
        self.track_info.configure(wraplength=body_wrap)
        self.preferences_status.configure(wraplength=body_wrap)
        self.toolbar_status.configure(wraplength=max(220, min(400, int(window_width - 240))))
        self.counter_label.configure(wraplength=max(260, int(window_width - 72)))

    def _sync_model_options(self):
        display = {"large-v3": "Large-v3", "turbo": "Turbo", "orukeet": "Orukeet",
                   "cohere-nano": "Cohere Nano"}.get(
            self.model_var.get(), "Large-v3",
        )
        if hasattr(self, "model_display_var"):
            self.model_display_var.set(display)
        self._refresh_model_controls()

    def _on_model_pick(self, display):
        model = {"Large-v3": "large-v3", "Turbo": "turbo", "Orukeet": "orukeet",
                 "Cohere Nano": "cohere-nano"}.get(display)
        if model:
            self.model_var.set(model)

    def _install_batch_preference_traces(self):
        self._batch_preference_traces = [
            self.model_var.trace_add("write", lambda *_: self._on_batch_preference_changed("model")),
            self.device_var.trace_add("write", lambda *_: self._on_batch_preference_changed("device")),
            self.vtt_var.trace_add("write", lambda *_: self._on_batch_preference_changed("vtt")),
            self.prompt_var.trace_add("write", lambda *_: self._on_batch_preference_changed("prompt")),
        ]
        self._sync_model_options()

    def _settings_payload(self, input_device_override=None):
        return {
            "model": self.model_var.get(),
            "device": {"Auto": "auto", "NVIDIA GPU": "cuda", "CPU": "cpu"}.get(self.device_var.get(), "auto"),
            "prompt": self.prompt_var.get(),
            "vtt": bool(self.vtt_var.get()),
            "input_device": self._mic_input if input_device_override is None else input_device_override,
        }

    def _save_portable_settings(self, input_device_override=None):
        """Save Batch values plus the committed mic identity (or a save-time override).

        A microphone picker should update ``_mic_input`` only after this returns
        True. Batch edits remain live if persistence fails; any later preference
        edit or explicit prompt flush retries the entire current settings view.
        """
        try:
            self._settings_store.save(self._settings_payload(input_device_override))
        except Exception:
            if self._preferences_dirty:
                self._preferences_save_failed = True
                self._set_preferences_save_error()
            settings_status = getattr(self, "settings_save_status", None)
            if input_device_override is not None and settings_status is not None and settings_status.winfo_exists():
                settings_status.configure(text="Microphone selection couldn’t be saved. Try again.")
            return False
        self._preferences_dirty = False
        self._preferences_save_failed = False
        self.preferences_status.configure(text="")
        self.preferences_status_wrap.grid_remove()
        settings_status = getattr(self, "settings_save_status", None)
        if settings_status is not None:
            try:
                if settings_status.winfo_exists():
                    settings_status.configure(text="")
            except Exception:
                pass
        return True

    def _set_preferences_save_error(self):
        message = "Changes apply for this session but couldn’t be saved"
        if hasattr(self, "preferences_status"):
            self.preferences_status.configure(text=message)
            self.preferences_status_wrap.grid()

    def _on_batch_preference_changed(self, name):
        if not self._preferences_ready:
            return
        self._sync_model_options()
        self._preferences_dirty = True
        if name == "prompt":
            if self._prompt_save_after is not None:
                try:
                    self.after_cancel(self._prompt_save_after)
                except Exception:
                    pass
            self._prompt_save_after = self.after(500, self._flush_prompt_settings)
            return
        if self._prompt_save_after is not None:
            try:
                self.after_cancel(self._prompt_save_after)
            except Exception:
                pass
            self._prompt_save_after = None
        self._save_portable_settings()

    def _flush_prompt_settings(self):
        if self._prompt_save_after is not None:
            try:
                self.after_cancel(self._prompt_save_after)
            except Exception:
                pass
            self._prompt_save_after = None
        if not self._preferences_ready or not self._preferences_dirty:
            return not self._preferences_save_failed
        return self._save_portable_settings()

    def _on_prompt_commit(self, _event=None):
        self._flush_prompt_settings()
        return "break"

    def _refresh_model_controls(self):
        if not hasattr(self, "prompt_entry"):
            return
        busy = bool(self._batch_running or getattr(self, "_mic_busy", False))
        prompt_state = "disabled" if busy or self.model_var.get() in NATIVE_MODELS else "normal"
        self.prompt_entry.configure(state=prompt_state)

    def _apply_batch_input_state(self, busy):
        if not hasattr(self, "entry"):
            return
        self._batch_inputs_locked = bool(busy)
        state = "disabled" if busy else "normal"
        for widget in (
            self.entry, self.browse_btn, self.model_combo, self.device_combo,
            self.vtt_cb,
        ):
            widget.configure(state=state)
        self._refresh_model_controls()
        self._update_track_control_state()
        self._update_open_folder_state()
        self.settings_button.configure(state=state)

    def _update_track_control_state(self):
        if not hasattr(self, "track_combo"):
            return
        enabled = bool(
            self._folder_valid and self._track_has_video
            and len(self._track_choices) > 1
            and not self._batch_running and not getattr(self, "_mic_busy", False)
        )
        self.track_combo.configure(state="normal" if enabled else "disabled")

    def _update_open_folder_state(self):
        if not hasattr(self, "open_btn"):
            return
        enabled = bool(self._folder_valid and not self._batch_running)
        self.open_btn.configure(state="normal" if enabled else "disabled")

    def _set_batch_controls(self, running):
        self._batch_running = bool(running)
        self._mic_controls()

    def _open_settings(self):
        if self._batch_running or self._mic_busy:
            return
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window = ctk.CTkToplevel(self)
        self.settings_window = window
        window.title("Recording microphone")
        window.geometry("440x190")
        window.minsize(390, 160)
        window.configure(fg_color=Theme.BG_WINDOW)
        window.transient(self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(0, weight=1)
        window.protocol("WM_DELETE_WINDOW", self._close_settings)
        controls = ctk.CTkFrame(
            window, fg_color=Theme.BG_SURFACE, corner_radius=0,
            border_width=2, border_color=Theme.TEXT_BRIGHT,
        )
        controls.grid(row=0, column=0, padx=12, pady=12, sticky="nsew")
        controls.grid_columnconfigure(0, weight=1)
        self._settings_vars = {}
        # RecordMixin's microphone-controls hook fills variables["input_device"]
        # and self._input_choices (display label -> persisted identity). The
        # Save action below commits that identity only after coordinator success.
        extra = getattr(self, "_settings_extra_controls", None)
        if callable(extra):
            extra(controls, self._settings_vars)
        if "input_device" not in self._settings_vars:
            ctk.CTkLabel(
                controls, text="Microphone selection is unavailable.",
                font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM,
            ).grid(row=1, column=0, padx=12, pady=5, sticky="w")

        self.settings_save_status = ctk.CTkLabel(
            controls, text="", font=Theme.FONT_SMALL,
            text_color=Theme.RED, anchor="w", wraplength=390,
        )
        self.settings_save_status.grid(row=6, column=0, padx=12, pady=(0, 2), sticky="ew")
        buttons = ctk.CTkFrame(controls, fg_color="transparent", corner_radius=0)
        buttons.grid(row=7, column=0, padx=12, pady=(2, 10), sticky="e")
        cancel = ctk.CTkButton(
            buttons, text="Cancel", width=82, height=30,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=0, command=self._close_settings,
        )
        cancel.pack(side="left", padx=(0, 7))
        keyboard_control(cancel, cancel.invoke)
        save_state = "normal" if "input_device" in self._settings_vars else "disabled"
        self.settings_save_button = ctk.CTkButton(
            buttons, text="Save", width=82, height=30,
            fg_color=Theme.TEXT_BRIGHT, hover_color=Theme.ACCENT,
            text_color=Theme.ON_ACCENT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.TEXT_BRIGHT,
            corner_radius=0,
            command=self._save_microphone_settings, state=save_state,
        )
        self.settings_save_button.pack(side="left")
        keyboard_control(self.settings_save_button, self.settings_save_button.invoke)
        window.bind("<Escape>", lambda _event: self._close_settings())
        window.grab_set()
        window.focus_set()

    def _close_settings(self):
        window = self.settings_window
        self.settings_window = None
        self.settings_save_status = None
        self.settings_save_button = None
        self._settings_vars = {}
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except Exception:
                pass

    def _save_microphone_settings(self):
        variables = getattr(self, "_settings_vars", {})
        if "input_device" not in variables:
            return
        choice = variables["input_device"].get()
        if choice.startswith("Previously selected device unavailable"):
            self.settings_save_status.configure(
                text="Previously selected microphone is unavailable. Select an input again.",
            )
            return
        try:
            identity = self._input_choices[choice]
        except (AttributeError, KeyError):
            self.settings_save_status.configure(text="Select an available recording microphone.")
            return
        if not self._save_portable_settings(input_device_override=identity):
            return
        # Commit identity only after the complete atomic settings save succeeds.
        self._mic_input = identity
        self._close_settings()

    # -- track helpers ------------------------------------------------------

    def _on_track_pick(self, _value=None):
        if not self._batch_running and not self._mic_busy:
            self._track_selected = True

    def _current_track_ordinal(self):
        label = self.track_var.get()
        for lbl, ordinal in getattr(self, "_track_choices", []):
            if lbl == label:
                return ordinal
        return None

    def _set_track_choices(self, choices):
        self._track_choices = choices
        labels = [label for label, _ordinal in choices]
        if hasattr(self, "track_combo"):
            self.track_combo.configure(values=labels)
            if labels:
                current = self.track_var.get()
                self.track_combo.set(current if current in labels else labels[0])
        self._update_track_control_state()

    def _inspect_tracks(self, folder: str):
        try:
            vids = sorted(
                f for f in os.listdir(folder)
                if f.lower().endswith(VIDEO_EXTS) and os.path.isfile(os.path.join(folder, f))
            )
        except Exception:
            vids = []
        choices: list[tuple[str, int | None]] = [("Auto — container default", None)]
        self._track_source = ""
        self._track_has_video = bool(vids)
        streams = []
        if vids:
            try:
                import transcribe_wav as _tw
                streams = _tw.probe_audio_streams(os.path.join(folder, vids[0])) or []
            except Exception:
                streams = []
            if streams:
                self._track_source = vids[0]
                for stream in streams:
                    ordinal = stream["index"]
                    parts = [stream.get("codec") or "audio"]
                    channels = stream.get("channels") or 0
                    if channels == 1:
                        parts.append("mono")
                    elif channels > 1:
                        parts.append(f"{channels}ch")
                    if stream.get("language"):
                        parts.append(f"[{stream['language']}]")
                    if stream.get("title"):
                        parts.append(stream["title"])
                    desc = " — ".join(part for part in parts if part)
                    choices.append((f"Stream {ordinal} (Track {ordinal + 1}) — {desc}", ordinal))
                self.track_info.configure(
                    text=f"Tracks detected from {vids[0]}. Selection chooses the audio stream; source media is not modified.",
                )
            else:
                for ordinal in range(DEFAULT_TRACK_ORDINAL + 1):
                    choices.append((f"Stream {ordinal} (Track {ordinal + 1})", ordinal))
                self.track_info.configure(
                    text=f"Could not detect tracks in {vids[0]}; manual Track 1–4 fallback is available. Selection does not modify the source media.",
                )
        else:
            self.track_info.configure(
                text="No video found. Audio track selection is available only for video files.",
            )

        previous_ordinal = self._current_track_ordinal()
        ordinals = [ordinal for _label, ordinal in choices]
        if self._track_selected and previous_ordinal in ordinals:
            pick = previous_ordinal
        else:
            pick = DEFAULT_TRACK_ORDINAL if DEFAULT_TRACK_ORDINAL in ordinals else None
            if self._track_selected and previous_ordinal not in ordinals:
                # A removed explicit stream falls back to the default selection.
                self._track_selected = False
        new_label = choices[ordinals.index(pick)][0] if pick is not None else choices[0][0]
        self.track_var.set(new_label)
        self._set_track_choices(choices)
        self.track_combo.set(new_label)

    # -- UI helpers ---------------------------------------------------------

    def _log(self, msg: str):
        # Smart-follow: capture whether view is at bottom before insert
        try:
            near_bottom = self.log.yview()[1] >= 0.98  # type: ignore[attr-defined]
        except Exception:
            near_bottom = True
        self.log.configure(state="normal")
        self.log.insert("end", msg.rstrip() + "\n")
        if near_bottom:
            try:
                self.log.see("end")
            except Exception:
                pass
        self.log.configure(state="disabled")

    def _set_status(self, msg: str):
        self.status_var.set(msg)
        low = (msg or "").lower().removesuffix(", 0 failed")
        if any(word in low for word in ("failed", "error", "not found", "cannot list")):
            color = Theme.RED
        elif any(word in low for word in ("transcribing", "loading", "downloading", "preparing", "checking", "installing", "cancel")):
            color = Theme.AMBER
        elif "finished" in low or "done" in low or "found" in low:
            color = Theme.GREEN
        else:
            color = Theme.TEXT_DIM
        self.toolbar_status.configure(text_color=color)

    def _set_progress(self, done: int, total: int):
        if total <= 0:
            self.progress.set(0)
        else:
            self.progress.set(max(0.0, min(1.0, done / total)))
        self.counter_var.set(f"{done} / {total}" if total else "")

    def _on_file_progress(self, done_seconds, total_seconds, elapsed, basis, base):
        """
        Live intra-file progress. Bar = (completed files basis + current file
        fraction) / total, so it moves within long files. Counter gains
        percent + transcribed/total audio time, plus an ETA extrapolated
        from elapsed wall clock once past ~2% audio progress.
        """
        if total_seconds and total_seconds > 0:
            p = max(0.0, min(1.0, done_seconds / total_seconds))
        else:
            p = 0.0
        if p < self._file_p:   # monotone — never slide backwards mid-file
            p = self._file_p
        self._file_p = p
        if self.total > 0:
            self.progress.set(max(0.0, min(1.0, (basis + p) / self.total)))
        label = f"{basis + 1} / {self.total} — {base}"
        if p > 0 and total_seconds and total_seconds > 0:
            eta = ""
            if p > 0.02 and elapsed > 0:
                eta = f" · ETA ~{self._fmt_mmss(elapsed * (1 - p) / p)}"
            label += f" · {int(round(p * 100))}% ({self._fmt_mmss(done_seconds)} / {self._fmt_mmss(total_seconds)}){eta}"
        elif elapsed > 0:
            label += f" · elapsed {self._fmt_mmss(elapsed)}"
        self.counter_var.set(label)

    def _fmt_mmss(self, seconds) -> str:
        s = max(0, int(round(seconds)))
        return f"{s // 60:02d}:{s % 60:02d}"

    def _on_folder_change(self, *_):
        if self._batch_running or self._mic_busy:
            return
        path = normalize_folder(self.folder_var.get())
        folder_key = os.path.normcase(os.path.normpath(path)) if path else ""
        if folder_key != self._track_folder:
            self._track_folder = folder_key
            self._track_selected = False
            self._track_source = ""
            self._track_has_video = False
            self.track_var.set("Auto — container default")
            self._set_track_choices([("Auto — container default", None)])

        if not path:
            self._folder_valid = False
            self._track_selected = False
            self._track_has_video = False
            self.track_info.configure(text="Choose a folder to inspect video audio tracks.")
            self._set_track_choices([("Auto — container default", None)])
            self._update_open_folder_state()
            self._set_status("")
            self.counter_var.set("")
            self._set_progress(0, 0)
            return
        if not os.path.isdir(path):
            self._folder_valid = False
            self._track_selected = False
            self._track_has_video = False
            self.track_info.configure(text="Audio track selection needs a valid folder containing video files.")
            self._set_track_choices([("Auto — container default", None)])
            self._update_open_folder_state()
            self._set_status("Folder not found")
            self.counter_var.set("")
            self._set_progress(0, 0)
            return

        self._folder_valid = True
        self._update_open_folder_state()
        try:
            media = [
                name for name in os.listdir(path)
                if name.lower().endswith(MEDIA_EXTS)
                and os.path.isfile(os.path.join(path, name))
            ]
        except Exception as exc:
            self._track_selected = False
            self._track_has_video = False
            self._set_track_choices([("Auto — container default", None)])
            self.track_info.configure(text=f"Could not inspect video tracks: {exc}")
            self._set_status(f"Cannot list folder: {exc}")
            self.counter_var.set("")
            self._set_progress(0, 0)
            return

        n = len(media)
        if n == 0:
            self._track_selected = False
            self._track_has_video = False
            self._set_track_choices([("Auto — container default", None)])
            self.track_info.configure(text="No supported media files. Audio track selection is unavailable.")
            self._set_status("No supported media files in this folder")
            self.counter_var.set("")
            self._set_progress(0, 0)
            self._update_open_folder_state()
            return

        self._inspect_tracks(path)
        status = f"Found {n} media file(s)"
        self._set_status(status)
        self.counter_var.set("")
        self._set_progress(0, n)
        self._update_open_folder_state()

    def _browse(self):
        initial = normalize_folder(self.folder_var.get())
        if not initial or not os.path.isdir(initial):
            initial = SCRIPT_DIR
        chosen = filedialog.askdirectory(parent=self, initialdir=initial, title="Choose folder with media files")
        if chosen:
            self.folder_var.set(chosen)
            self._on_folder_change()

    def _on_close(self):
        if self._closing:
            return
        if self._mic_state in ('transcribing', 'saving', 'stopping', 'discarding'):
            messagebox.showinfo('Please wait', 'The current microphone job must finish before closing.', parent=self)
            return
        if self._mic_state in ('recording', 'failed', 'unsaved'):
            if not messagebox.askyesno('Close', 'Discard the current recording or unsaved transcript and close?', parent=self):
                return
            if self._mic_state == 'recording':
                self._mic_state = 'discarding'
                self._request_capture_discard()
            else:
                self._remove_mic_audio()
                self._pending_entry = None
                self._mic_state = 'idle'
        if self._batch_running:
            if not messagebox.askyesno('Close', 'Cancel the batch after the current file and close?', parent=self):
                return
            self.cancel_event.set()
        self._closing = True
        self._wait_for_close()

    def _wait_for_close(self):
        capture_busy = self._mic_state in ('recording', 'discarding', 'stopping', 'transcribing', 'saving')
        if capture_busy or (self.worker and self.worker.is_alive()) or (self._mic_thread and self._mic_thread.is_alive()):
            self.after(100, self._wait_for_close)
            return
        if not self._remove_mic_audio():
            self._closing = False
            return
        self._flush_prompt_settings()
        self.destroy()

    def _open_folder(self):
        path = normalize_folder(self.folder_var.get())
        if path and os.path.isdir(path):
            try:
                os.startfile(path)  # type: ignore[attr-defined]
            except Exception:
                subprocess.Popen(f'explorer "{path}"')

    def _on_transcribe(self):
        if self._batch_running:
            if self.worker and self.worker.is_alive():
                self.cancel_event.set()
                self._set_status("Cancelling after current file...")
                self.transcribe_btn.configure(state="disabled")
            return

        if getattr(self, "_mic_busy", False):
            messagebox.showwarning("Microphone busy", "Stop recording before starting a batch.", parent=self)
            return

        folder = normalize_folder(self.folder_var.get())
        if not folder:
            messagebox.showwarning("No folder", "Paste or browse to a folder containing media files first.", parent=self)
            return
        if not os.path.isdir(folder):
            messagebox.showerror("Folder not found", f"Not a directory:\n{folder}", parent=self)
            return

        model_choice = self.model_var.get()
        ok, msg = check_bootstrap(SCRIPT_DIR, model_choice)
        if not ok:
            if getattr(sys, 'frozen', False) or model_choice in NATIVE_MODELS:
                messagebox.showinfo("Setup needed", msg, parent=self)
                self._log(msg)
                return
            else:
                if not messagebox.askyesno("Setup needed",
                    msg + "\n\nClick Yes to auto-install now (needs internet), or No to cancel and run Transcribe_WAVs.bat manually.",
                    parent=self):
                    self._log(msg)
                    return

        try:
            files = sorted(
                os.path.join(folder, f)
                for f in os.listdir(folder)
                if f.lower().endswith(MEDIA_EXTS)
                and os.path.isfile(os.path.join(folder, f))
            )
        except Exception as e:
            messagebox.showerror("Error", f"Cannot list folder:\n{e}", parent=self)
            return
        if not files:
            messagebox.showinfo("No files", "No supported media files found in that folder (top level only).", parent=self)
            return

        # Flush pending prompt persistence before taking the immutable worker
        # snapshot. A save failure is non-fatal: current-session values remain
        # usable and the worker still uses exactly what the user selected.
        self._flush_prompt_settings()
        self.total = len(files)
        self._set_progress(0, self.total)
        self._set_status("Preparing...")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._log(f"Found {self.total} media file(s) in {folder}")
        self._log(f"App dir: {SCRIPT_DIR} ({'frozen exe' if getattr(sys, 'frozen', False) else 'source'})")
        track_label = self.track_var.get() or "Auto"
        track_note = "container default" if self._current_track_ordinal() is None else f"{track_label}"
        self._log(f"Model: {model_choice} | Audio track: {track_note}")
        if self.vtt_var.get():
            self._log("VTT output enabled — will write .vtt beside each .txt")
        try:
            self.transcribe_btn.configure(text="Cancel", fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER, text_color=Theme.TEXT_BRIGHT, border_color=Theme.BORDER_STRONG, state="normal")
            self.open_btn.configure(state="disabled")
        except Exception:
            pass
        self.cancel_event.clear()
        self._set_batch_controls(True)

        write_vtt_flag = bool(self.vtt_var.get())
        device = {"Auto": "auto", "NVIDIA GPU": "cuda", "CPU": "cpu"}.get(self.device_var.get(), "auto") if model_choice in NATIVE_MODELS else "auto"
        prompt_hint = self.prompt_var.get() if model_choice not in NATIVE_MODELS else ""
        self.worker = threading.Thread(
            target=self._run_job,
            args=(files, write_vtt_flag, model_choice, self._current_track_ordinal(), prompt_hint, device),
            daemon=True,
        )
        self.worker.start()

    def _prepare_source_deps(self, status_fn=None):
        """Install the faster-whisper stack in source mode (Record's Whisper path)."""
        return ensure_source_deps(SCRIPT_DIR, log_fn=status_fn, status_fn=status_fn)

    # -- Worker (background thread) -----------------------------------------

    def _run_job(self, files, write_vtt_flag: bool, model_name: str = "large-v3", stream_ordinal=None, prompt_hint: str = "", device: str = "auto"):
        model = None
        result = (0, 0, len(files))
        q = self.msg_queue
        def qlog(m): q.put(("log", str(m)))
        def qstatus(m): q.put(("status", str(m)))
        try:
            if model_name not in NATIVE_MODELS and not getattr(sys, 'frozen', False) and not ENGINE_AVAILABLE:
                qstatus("Installing dependencies...")
                if not ensure_source_deps(SCRIPT_DIR, log_fn=qlog, status_fn=qstatus):
                    qlog("ERROR: dependencies not ready. Restart GUI after install or run Transcribe_WAVs.bat")
                    return
                try:
                    import importlib
                    import transcribe_wav as _tw  # noqa: F401
                    globals()["transcribe_wav"] = _tw
                    importlib.invalidate_caches()
                except Exception as e:
                    qlog(f"ERROR: still cannot import engine after install: {e}")
                    return

            import transcribe_wav
            tools_dir = os.path.join(SCRIPT_DIR, ".tools")
            if os.path.isdir(tools_dir) and tools_dir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = tools_dir + os.pathsep + os.environ.get("PATH", "")

            # Compose once for the whole batch via the shared helper; warnings
            # (keyword-list shape, very long prompt) land in the log once.
            prompt, prompt_hint_clean, prompt_warnings = (transcribe_wav.compose_prompt(prompt_hint)
                if model_name not in NATIVE_MODELS else (None, None, []))
            for w in prompt_warnings:
                q.put(("log", f"WARNING: {w}"))

            # Partition before loading the model: skip names must track the
            # engine's write names (incl. _sN suffix for non-default tracks),
            # and a folder with nothing to do skips the model load entirely.
            pending, skipped_pairs = transcribe_wav.filter_pending(files, stream_ordinal, force=False)
            for spath, found in skipped_pairs:
                q.put(("log", f"SKIPPED: {os.path.basename(spath)} — output exists ({os.path.basename(found)})"))
            if skipped_pairs:
                q.put(("progress", (len(skipped_pairs), "")))
            if not pending:
                result = (0, len(skipped_pairs), 0)
                return

            if model_name not in NATIVE_MODELS or any(not p.lower().endswith('.wav') for p in pending):
                qstatus("Checking ffmpeg...")
                if not ensure_ffmpeg(SCRIPT_DIR, log_fn=qlog, status_fn=qstatus):
                    qlog("ERROR: ffmpeg setup failed. Put ffmpeg.exe into .tools manually or check internet.")
                    qlog(f"Get it from {FFMPEG_URL}")
                    result = (0, len(skipped_pairs), len(pending))
                    return

            q.put(("status", f"Loading model ({model_name}, {device if model_name in NATIVE_MODELS else 'auto compute'})..."))
            def setup_status(message):
                qstatus(message)
                qlog(message)
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    model, compute_used = transcribe_wav.load_model(
                        model_name, "auto", device=device, app_dir=SCRIPT_DIR, setup_status=setup_status)
                self._active_model = model
                captured = buf.getvalue()
                if captured.strip():
                    for line in captured.strip().splitlines():
                        q.put(("log", line.rstrip()))
                q.put(("log", f"Model ready — {model_name} / {compute_used}"))
            except Exception as e:
                try:
                    captured = buf.getvalue()  # type: ignore
                    if captured.strip():
                        for line in captured.strip().splitlines():
                            q.put(("log", line))
                except Exception:
                    pass
                q.put(("log", f"ERROR loading model: {e}"))
                import traceback as _tb
                q.put(("log", _tb.format_exc().strip()))
                result = (0, len(skipped_pairs), len(pending))
                return

            success = 0
            failed = 0
            done_count = len(skipped_pairs)   # skips already advanced the bar above

            for wav_path in pending:
                if self.cancel_event.is_set():
                    q.put(("log", "Cancelled by user."))
                    break

                base = os.path.basename(wav_path)

                q.put(("status", f"Transcribing {base}..."))
                q.put(("progress_label", f"{done_count + 1} / {len(files)} — {base}"))
                q.put(("progress", (done_count, base)))

                # Live output: engine stdout/stderr stream into the log as
                # printed; per-file lines are kept for post-hoc error scanning.
                t0 = time.monotonic()
                file_lines: list = []
                last_emit = 0.0
                def _on_engine_progress(done_seconds, total_seconds):
                    nonlocal last_emit
                    now = time.monotonic()
                    if now - last_emit < 0.5:   # throttle UI queue traffic
                        return
                    last_emit = now
                    q.put(("file_progress", (done_seconds, total_seconds, now - t0, done_count, base)))
                writer = QueueWriter(q, file_lines)
                try:
                    with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                        ok = transcribe_wav.transcribe_file(
                            wav_path, model, compute_used,
                            prompt=prompt,
                            user_prompt=prompt_hint_clean,
                            terms=None,
                            use_vad=True,
                            style_retry=True,
                            write_vtt_flag=write_vtt_flag,
                            stream_index=stream_ordinal,
                            progress_callback=_on_engine_progress,
                            log_progress=False,
                        )
                    if ok:
                        q.put(("log", f"DONE: {base}"))
                        success += 1
                    else:
                        last_err = ""
                        for line in reversed(file_lines):
                            if "ERROR" in line or "Traceback" in line or "Failed" in line:
                                last_err = line.strip()
                                break
                        if last_err:
                            q.put(("log", f"FAILED: {base} — {last_err}"))
                        else:
                            q.put(("log", f"FAILED: {base} — see log above"))
                        failed += 1
                except Exception as e:
                    q.put(("log", f"FAILED: {base} — {e}"))
                    import traceback as _tb2
                    q.put(("log", _tb2.format_exc().strip()))
                    failed += 1

                done_count += 1
                q.put(("progress", (done_count, base)))

            result = (success, len(skipped_pairs), failed)

        except Exception as e:
            import traceback as _tb
            q.put(("log", f"Worker crashed: {e}"))
            q.put(("log", _tb.format_exc().strip()))
            result = (0, 0, len(files))
        finally:
            self._active_model = None
            close = getattr(model, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as e:
                    qlog(f"WARNING: model cleanup failed: {e}")
            q.put(("done", result))

    # -- Queue polling (main thread) ----------------------------------------

    def _poll_queue(self):
        busy = bool(self._batch_running or getattr(self, "_mic_busy", False))
        if busy != self._batch_inputs_locked:
            self._apply_batch_input_state(busy)
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "status":
                    self._set_status(str(payload))
                elif kind == "progress":
                    done, _base = payload
                    self._file_p = 0.0
                    self._set_progress(done, self.total)
                elif kind == "progress_label":
                    self.counter_var.set(str(payload))
                elif kind == "file_progress":
                    done_seconds, total_seconds, elapsed, basis, base = payload
                    self._on_file_progress(done_seconds, total_seconds, elapsed, basis, base)
                elif kind == "done":
                    success, skipped, failed = payload
                    total = self.total
                    done_val = success + skipped + failed
                    self._set_progress(done_val, total)
                    if self.cancel_event.is_set():
                        self._set_status(f"Cancelled — {success} transcribed, {skipped} skipped, {failed} failed")
                        self._log(f"Cancelled: {success} transcribed, {skipped} skipped, {failed} failed out of {total}")
                    else:
                        self._set_status(f"Finished: {success} transcribed, {skipped} skipped, {failed} failed")
                        self._log(f"Finished: {success} transcribed, {skipped} skipped, {failed} failed out of {total}")
                    try:
                        self.transcribe_btn.configure(text="Transcribe", fg_color=Theme.TEXT_BRIGHT, hover_color=Theme.ACCENT, text_color=Theme.ON_ACCENT, border_color=Theme.TEXT_BRIGHT, state="normal")
                        self._update_open_folder_state()
                    except Exception:
                        pass
                    self._set_batch_controls(False)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
