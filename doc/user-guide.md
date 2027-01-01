# User Guide

![Batch workspace](../App-Picture.png)

> The screenshot above predates Record/Library/Batch and the Teleprompter restyle, so it does not show the current styling.

## Quick start — GUI (2 min)

1. **Unzip anywhere writable** (not `Program Files` — `.tools/` needs write). Keep `Transcribe_GUI.exe` + `Transcribe_WAVs.bat` + `transcribe_wav.py` together for the zip path; **exe alone** is enough for the exe path (no Python needed).
2. Double-click `Transcribe_GUI.exe` (no console). The dark navy/slate window opens on **Record**. **Settings** selects the recording microphone only.
3. Open **Batch**. Under **Source**, paste a folder path or click **Browse…**. **Open folder** opens the selected folder.
4. **Audio track (videos)** — choose a track in **Source** after selecting a folder. The GUI probes the first video and selects **Track 4** when offered; otherwise it uses **Auto — container default**. If probing fails, manual **Track 1–4** choices are available. The selection applies only to the current folder, chooses an audio stream, and does not modify the source media. Single-track files and `.wav`s ignore it; non-default tracks write `video_s4.txt` so outputs never collide.
5. Under **Transcription options**, select **Model** — `Large-v3 (~3GB)`, `Turbo (~1.6GB)`, `Orukeet` (Native F16 model ~1.30 GB), or `Cohere Nano` (Cohere Transcribe 2 Nano, Q8_0 GGUF ~528 MB). For Orukeet/Cohere Nano choose **Device**: Auto, NVIDIA GPU, or CPU; this device is also used by Record. Auto attempts CUDA and falls back to CPU if unavailable; setup and fallback appear in the log. Add an optional Whisper **Prompt hint** and enable **Also write .vtt** if you need `WEBVTT` subtitles. Model, device, prompt, and VTT preferences autosave; the folder and track are not saved.
6. Click **Transcribe**. The **Activity log** shows `SKIPPED` (an existing `.txt` or `.vtt`) / `DONE` / `FAILED` per file. Progress and the current-file counter advance during transcription; click **Cancel** to stop after the current file.
7. Delete existing `.txt` and/or `.vtt` outputs to re-transcribe them next run. Resize the window as needed (`820×620` by default, minimum `620×440`).

> First run says `Setup not complete`? Double-click `Transcribe_WAVs.bat` once, wait for `Finished: X transcribed`, then relaunch the GUI. Never run the exe from a cloud-synced temp folder on first run (OneDrive locks `.tools`).

## Microphone dictation and library

1. Open **Settings** to select an input microphone, or use the Windows system default. Settings contains microphone selection only. Grant Windows microphone access to desktop apps if prompted. Recording transcribes with the model currently selected under **Batch → Transcription options** — Whisper, Orukeet, or Cohere Nano — using the Batch **Device** (Auto, NVIDIA GPU, or CPU) for native models; first use may need internet to download the model and runtime.
2. In **Record**, click **Record**, speak, then click **Stop & Transcribe**. The level bar beside the timer shows audio arriving; if it stays empty and the status reports no signal after three seconds, the selected microphone is not delivering audio — choose another in **Settings**. Use **Discard** to abandon a take. A take stops and transcribes automatically at 30 minutes. Transcription runs locally after recording ends, not while you speak.
3. Select **Copy transcript** to copy the complete result manually; the app does not change the clipboard automatically or paste into another application.
4. Successful transcripts appear in **Library**, newest first. Select one to read, copy, or delete it; deletion requires confirmation. The library loads 50 entries initially and offers **Load more**.

**Privacy and storage:** Microphone transcripts and settings are plaintext in `app-data/` beside the executable or source app; move that folder with the app to keep your history. Protect that folder and delete library entries when no longer needed. Recording writes a temporary WAV; it is normally removed after transcription or discard, but a crash or forced termination can leave temporary audio on disk. Check your system temporary folder and remove leftover recordings if needed. Batch output files remain beside their source media.

**Source setup:** Install `sounddevice` in the same Python environment that runs the GUI, for example `.venv\Scripts\python -m pip install sounddevice`. The Windows wheel provides PortAudio; the packaged executable includes it and does not need a separate Python install.

## One-click batch — no GUI

1. Put `Transcribe_WAVs.bat` + `transcribe_wav.py` beside your media files.
2. Double-click the bat. It reuses the same track default (`--stream 3`); edit that flag inside the bat to change it.
3. Console stays open — `START → DONE/FAILED` per file, summary `Finished: X transcribed, Y skipped, Z failed`.

## Video track details

- The **Batch → Source** dropdown defaults to **Stream 3 (Track 4)** when available, otherwise **Auto — container default**. It is populated from the first video via `PyAV` (`probe_audio_streams`). If probing fails, manual **Track 1–4** choices are offered. Labels show `Stream i (Track i+1) — codec, ch, [lang] title`; the choice applies only to the current folder and selects an audio stream without modifying the source media.
- If the chosen ordinal exceeds a file's stream count, the engine clamps to the last stream with a `NOTE:` and still writes with `_sN` suffix.
- CLI: `python transcribe_wav.py "folder" --stream 2` (0-based), `--stream -1` = `Auto`.

## Model & output notes

- **VTT:** **Batch → Transcription options → Also write .vtt** or CLI `--vtt` → `WEBVTT` with `HH:MM:SS.mmm -->`.
- **Skip behavior:** a file is skipped when its `.txt` **or** `.vtt` output already exists beside it (plain or `_sN`-suffixed name for the *selected* track — so picking a different stream can still produce additional `_sN` outputs). Fully-transcribed folders finish without loading the model. To redo a file, delete its output(s), or use CLI `--force`.
- **Other models:** GUI offers Large-v3, Turbo, Orukeet, and Cohere Nano; engine accepts other `faster-whisper` name via CLI `--model large-v3-turbo / distil-large-v3 / small.en …`. Cohere Nano on the CLI: `python transcribe_wav.py "folder" --model cohere-nano --device cpu` (or `cuda`/`auto`).
- **Prompt:** Prompt hints apply to Whisper models only. The GUI disables the field for Orukeet and Cohere Nano and restores its value when switching back; neither uses Whisper prompts or hotwords. For Whisper, the built-in `DEFAULT_PROMPT` is a content-neutral **style anchor** ("This is a scripted voiceover with full sentences, proper capitalization, and punctuation.") that keeps formatting stable on any video. For a content hint, type a sentence into the GUI **Prompt** field (e.g. `Podcast interview, two hosts. Gaming commentary.`) or use CLI `--prompt "Sentence."` — the hint is appended to the anchor and is also fed to the style-collapse retry. Keyword lists belong in `--terms "BossName, Item"` (hotwords); a comma-only prompt gets a warning, and very long prompts (~600+ chars) are truncated by Whisper's ~224-token conditioning window.
- **Setup and offline use:** first use of a model requires internet and disk space for its assets. Orukeet downloads its Native F16 model (~1.30 GB) and native CPU/CUDA runtime as needed; Cohere Nano downloads its Q8_0 GGUF (~528 MB) plus the transcribe.cpp runtime (CPU ~18 MB, always; CUDA ~260 MB when selected) into `.tools/models/cohere` and `.tools/runtimes/cohere`. A first CPU-only Cohere Nano run downloads ~546 MB; selecting CUDA also downloads the CUDA 12 runtime that its `ggml-cuda.dll` links against — two pinned NVIDIA wheels (~557 MB) whose three DLLs keep ~736 MB on disk, plus their NVIDIA license files, in `.tools/runtimes/cohere/cuda-deps` — so a first GPU run downloads ~1.36 GB. Setup status and Auto fallback are logged. Existing Q8 caches are not used by the Orukeet F16 backend. First Orukeet use after upgrading requires downloading F16; installed native runtimes can be reused. Once the required assets are installed, transcription works offline. Whisper models use `%USERPROFILE%\.cache\huggingface`.
- **Switching models:** existing selected-track `.txt` or `.vtt` outputs still count as done. Delete both existing outputs or use CLI `--force` to regenerate them; selecting another model alone does not overwrite them.
- **Source use:** Python 3.10 or newer is required; the packaged exe does not require Python.

## When to use which

- **GUI** for interactive work (Record opens first; Batch provides progress, track selection, and cancel).
- **Batch bat** for headless folders or for recipients who just double-click.
