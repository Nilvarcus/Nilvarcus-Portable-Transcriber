# Troubleshooting

## 1-min checklist before filing

- Folder path pasted correctly? Try `Browse…` to normalize it (trims quotes, expands `~`).
- Top level only — files in subfolders are not scanned by design.
- Writable folder? Don’t run the exe from `Program Files`, a locked OneDrive sync, or a zip preview.
- First run? Needs internet + ~5GB free (`.tools` + model + temp wav).

| Symptom | Fix |
|---|---|
| `Folder not found` | Use `Browse…`; path is absolutized — check drive letter and quotes. |
| `No supported media files` | Supported `wav mp3 m4a flac ogg aac mp4 mov mkv webm` — top level only. |
| `Engine import failed` / `Setup not complete` | Source run: double-click `Transcribe_WAVs.bat` once (creates `.venv` + installs `faster-whisper soundfile av numpy customtkinter`). Bat retries `venv` vs current Python. |
| `ffmpeg download failed` | Check internet; manual fix: drop `ffmpeg.exe` (+ `ffprobe.exe`) into `.tools/` from https://www.gyan.dev/ffmpeg/builds/ or BtbN releases. Up to `80MB` download. |
| `pip install failed` | Disk/internet; manual: `.venv\Scripts\pip install faster-whisper soundfile av numpy customtkinter` or `python -m pip install …`. |
| Microphone unavailable or recording fails | Allow microphone access for desktop apps in Windows privacy settings, check that the device is connected and available, and reselect it in **Settings**. Check free disk space if recording cannot be written; reduce input load if overflow is reported. |
| `sounddevice` / PortAudio missing | For source use, install in the Python environment running the GUI: `.venv\Scripts\python -m pip install sounddevice`. For an exe rebuild, run `build_exe.bat` with internet access; it installs sounddevice and bundles the Windows PortAudio DLL. |
| Leftover recording after a crash or forced termination | Temporary WAV audio may remain in the system temporary folder. Inspect and delete leftover recordings manually; normal completion or discard removes temporary audio. Microphone transcripts and settings are plaintext in `app-data/` beside the app. |
| Wrong transcript on video | Track mismatch — game audio vs VO. Try other `Stream N` in GUI dropdown or CLI `python transcribe_wav.py folder --stream N` / `--stream -1` (Auto). Engine clamps OOR with `NOTE:` and uses `_sN` suffix. |
| `Out of memory / CUDA / cublas` | Whisper uses `cuda float16 → cuda int8_float16 → cpu int8` fallback. For Orukeet, Auto attempts NVIDIA CUDA then falls back to CPU if unavailable; check the setup log or select CPU. Close VRAM-heavy apps if necessary. |
| Progress stuck / `Cancel` | `Cancel` finishes **current file** then stops by design; reopen GUI if header stays `Working`. |
| Orukeet setup fails | Check internet and disk space for the Native F16 model (~1.30 GB) plus native runtime. Review the setup log; download or checksum failures must be resolved and do not trigger CPU fallback. Existing Q8 caches are not used by the F16 backend; first use after upgrading requires downloading F16, but existing native runtimes can be reused. After required assets are installed, transcription works offline. |
| `Cohere CUDA 12 runtime missing at …` | The pinned NVIDIA CUDA 12 DLLs are gone from `.tools/runtimes/cohere/cuda-deps`. Delete that folder and run again with Device Auto or NVIDIA GPU so setup downloads and verifies them (~557 MB, ~736 MB on disk). |
| `CUDA backend did not load (NVIDIA driver may not support CUDA 12)` | The CUDA 12 runtime is installed but the driver registered no CUDA device — typically an NVIDIA driver without CUDA 12 support, or a driver update that needs a reboot. Update the NVIDIA driver and retry, or select CPU. Cohere Nano with Auto falls back to CPU automatically in this case; an explicit NVIDIA GPU choice reports the message instead. |
| Orukeet ignores prompt | Prompt hints and Whisper hotwords are not supported by Orukeet. Switch to a Whisper model to use them. |
| Want overwrite | Delete the output(s) — `.txt` and/or `.vtt`, e.g. `video_s4.txt` — or CLI `python transcribe_wav.py "file.wav" --force --vtt`. `SKIPPED` means the `.txt` **or** `.vtt` output for the selected track already exists, even if you selected a different model. |
| SmartScreen `protected your PC` | `More info → Run anyway`; unblock `.bat` via `Properties → Unblock`. |
| `GUI says Setup not complete` after bat | Wait for bat `Finished:` line; relaunch exe. If still stuck, `py --version` ≥ 3.10? |
| Rebuild exe fails | `.venv\Scripts\pyinstaller --noconfirm Transcribe_GUI.spec` (or `build_exe.bat` — auto-installs `customtkinter`, `sounddevice`, and `pyinstaller` if missing) → `dist/Transcribe_GUI.exe ~94MB`, `--noconsole`. |

## Diagnostic commands

```bat
python --version
.venv\Scripts\python -c "import faster_whisper,customtkinter,av,sounddevice; print('ok')"
.venv\Scripts\python -m py_compile transcribe_gui.pyw transcribe_wav.py
Transcribe_WAVs.bat
python transcribe_wav.py "E:\path\to\folder" --stream 3 --vtt
```

## Where things live

- `.tools/ffmpeg.exe` — beside exe/bat (portable).
- `.tools/models/cohere/`, `.tools/runtimes/cohere/` — Cohere Nano Q8_0 GGUF, the transcribe.cpp CPU/CUDA runtimes, and the CUDA 12 runtime (`cuda-deps/`) with its NVIDIA license files.
- `.venv/` — beside source (ignore in git).
- `%USERPROFILE%\.cache\huggingface` — global model cache; delete to force re-download.
- Outputs — `same-name.txt` beside each input; video non-default `_s4.txt` + `_s4.vtt` if VTT enabled.
- Logs — dark `CTkTextbox` in GUI; bat shows live stdout.
