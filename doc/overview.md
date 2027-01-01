# Overview

## In one line
Local, portable transcriber: any folder of `wav/mp3/m4a/flac/ogg/aac/mp4/mov/mkv/webm` → one `.txt` (and optional `.vtt`) per file, written beside the source. No cloud upload after the first model download.

## Who it's for
Game commentary / voiceover capture where the DaVinci "Track 4 = VO" convention matters, and you want no cloud upload after the first model download. Pairs visually with **Clickable Timestamp Recorder** — same `Theme`, rounded frames, and fonts so both apps feel like a suite.

## What it does (current capabilities)
- **Navy/slate suite shell** — `customtkinter`, `820×620` by default (min `620×440`), `Segoe UI`, rounded panels, and blue primary actions. The **Record** tab opens first; **Library** and **Batch** are separate tabs. The shell's **Settings** window selects the recording microphone only.
- **Two entry points** — `Transcribe_GUI.exe` / `transcribe_gui.pyw` (CTk window, no console) and `Transcribe_WAVs.bat` (one-click console batch).
- **Video-aware** — **Batch → Source** probes the first video's audio tracks with `PyAV`; it defaults to Track 4 when offered, otherwise **Auto — container default**. If probing fails, manual Track 1–4 choices remain available. The folder-scoped choice selects an audio stream via `ffmpeg -map 0:a:N` without modifying source media; non-default tracks use an `_sN` output suffix.
- **Three models** — Whisper `Large-v3` and `Turbo`, plus Orukeet's Native F16 model (~1.30 GB). Whisper uses automatic compute selection, Silero VAD and Whisper-specific filters. Orukeet supports CPU and NVIDIA CUDA; Auto attempts CUDA and falls back to CPU if unavailable. Prompt hints apply only to Whisper.
- **Self-bootstrapping** — portable `ffmpeg` to `.tools/`, `faster-whisper/soundfile/av/numpy/customtkinter` to `.venv` (source path), Whisper models to `%USERPROFILE%\.cache\huggingface` and Orukeet assets to `.tools/` (reused).

## How it feels (30 sec)
The app opens on **Record**. For batch work, open **Batch**, choose a folder under **Source**, then set the model, Orukeet device, optional Whisper prompt hint, and VTT output under **Transcription options**. Model, device, prompt, and VTT preferences autosave; folder and track do not. The track selection belongs to the current folder. **Transcribe** updates progress and the **Activity log** with `SKIPPED`/`DONE`/`FAILED`; **Cancel** stops after the current file, and **Open folder** opens the selected source folder. **Settings** is for microphone selection.

## Deliberate limits
- Windows 10/11 primary; mac/Linux not targeted.
- Folder scan = top level only, not recursive.
- One job at a time (queue + `Cancel` after current file).
- No cloud transcription or batch transcript editing. Batch outputs are written beside media; Record transcripts and settings use local `app-data/` storage.
- Windowed exe has no console: all `print()` is redirected to the log (`io.StringIO` dummy + `redirect_stdout`).
- First use needs internet and disk space for the selected model and runtime; subsequent runs can work offline once the necessary assets are installed. Switching models does not bypass existing-output skips.
