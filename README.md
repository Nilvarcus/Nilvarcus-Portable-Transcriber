# Portable WAV/Media Transcriber

![Portable WAV/Media Transcriber — restyled Batch workspace](App-Picture.png)

> One-click local transcriber for `wav` / `mp3` / `m4a` / `flac` / `ogg` / `aac` / `mp4` / `mov` / `mkv` / `webm` using `faster-whisper` (Large-v3 or Turbo), Orukeet, or Cohere Nano. One `.txt` (+ optional `.vtt`) per file, written beside the source. No cloud upload after the first model download.

## Quick start — GUI (recommended)

1. Double-click `Transcribe_GUI.exe` (or `transcribe_gui.pyw` from source). The Nilvarcus black/white/red restyled window opens on **Record**; **Settings** holds the recording microphone, native device, Whisper prompt, and VTT preferences.
2. Open **Batch**. In **Source**, browse to your media folder. The first video's tracks are probed: **Track 4** is selected when offered, otherwise **Auto — container default**. If probing fails, the GUI offers manual **Track 1–4** choices. Track selection chooses an audio stream without modifying the media and applies only to the current folder.
3. In **Transcription options**, choose **Model** (`Large-v3` ~3GB, `Turbo` ~1.6GB, `Orukeet` Native F16 ~1.30 GB, or `Cohere Nano` Q8 ~528 MB), the **Device** for Orukeet/Cohere Nano (also used by Record), an optional Whisper **Prompt hint**, and **Also write .vtt**. Model, device, prompt, and VTT preferences autosave; the source folder and audio track are not saved.
4. Click **Transcribe** → progress and the **Activity log** show `SKIPPED`/`DONE` per file. **Cancel** stops after the current file. **Open folder** opens the selected folder. Delete existing `.txt` and/or `.vtt` outputs to re-transcribe them next run.

> First use requires internet to download ffmpeg and the selected model/runtime; allow enough free disk space. Orukeet uses the Native F16 model (~1.30 GB) with the native CPU or NVIDIA CUDA runtime. Cohere Nano (Cohere Transcribe 2 Nano, 450M) uses the Q8_0 GGUF (~528 MB) on the transcribe.cpp native runtime — CPU (~18 MB) or NVIDIA CUDA (~260 MB) plus the CUDA 12 runtime `ggml-cuda.dll` links against (two pinned NVIDIA wheels, ~557 MB, whose three DLLs keep ~736 MB on disk after unzipping, license files included) — no PyTorch needed. A first CPU-only Cohere Nano run downloads ~546 MB; a first GPU run downloads ~1.36 GB. For both, Auto tries NVIDIA CUDA and falls back to CPU if CUDA initialization or inference fails; setup and fallback are logged. Download or verification failures are reported instead of triggering fallback. Native assets are stored in `.tools/` beside the executable (Cohere under `.tools/models/cohere` and `.tools/runtimes/cohere`, with the CUDA 12 runtime in `.tools/runtimes/cohere/cuda-deps`); once required assets are installed, transcription runs offline. Existing Q8 caches are not used by the Orukeet F16 backend. First Orukeet use after upgrading requires downloading F16; existing native runtimes can be reused. Existing `.txt` or `.vtt` outputs are skipped even when switching models; remove outputs or use CLI `--force` to redo them.

## Microphone dictation

Open **Record**, choose a microphone in **Settings** if needed, then click **Record** and **Stop & Transcribe**. Recording transcribes locally with the model selected in Batch (Whisper, Orukeet, or Cohere Nano) and that model's device when native; use **Copy transcript** to copy the result manually. The clipboard is never changed automatically. Recordings stop automatically at 30 minutes. Successful transcripts are saved in the local **Library**, where they can be copied or deleted.

Microphone transcripts and settings are stored as plaintext in `app-data/` beside the executable or source app. Recording uses a temporary WAV, normally deleted after processing or discard; a crash or forced termination can leave temporary audio behind. Protect and clean up these files as appropriate. Source users need `sounddevice` installed in the Python environment running the GUI (`python -m pip install sounddevice`); packaged builds include PortAudio.

## Batch alternative (no GUI)

Put `Transcribe_WAVs.bat` + `transcribe_wav.py` beside your media and double-click the bat — same outputs, console log. Edit `--stream N` in the bat to change the default video audio track.

## Requirements

- Windows 10/11; Python 3.10+ for source use. The packaged exe does not require Python.
- Internet for first-time downloads of the selected model/runtime; transcription works offline after setup.

## Notes

- **Video audio track:** choose it in **Batch → Source** or via CLI `--stream N` (`-1` = Auto / container default). The GUI uses the first video's probed tracks, defaults to Track 4 when offered, and offers manual Tracks 1–4 if probing fails. It selects the stream without changing the media; non-default tracks write a suffixed output (`video_s4.txt`) so different tracks never collide.
- **Subtitles:** tick **Also write .vtt** under **Batch → Transcription options** or pass `--vtt` on the CLI.
- **Prompt:** hints and Whisper-specific terms apply to Whisper only; Orukeet and Cohere Nano do not use them.

## Docs

Full detail lives in [`doc/`](doc/README.md): [Overview](doc/overview.md) · [User Guide](doc/user-guide.md) · [Architecture](doc/architecture.md) · [Troubleshooting](doc/troubleshooting.md)
