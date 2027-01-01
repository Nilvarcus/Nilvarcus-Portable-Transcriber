# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2] - 2027-01-01

### Added
- **Microphone dictation** — record from the system default or a selected input device, then transcribe locally with Orukeet. Stop and transcribe, discard, or retry a failed transcription; recordings stop automatically after 30 minutes.
- **Transcript library** — microphone transcripts appear immediately with a Copy button and are saved for later browsing, copying, or confirmed deletion. Batch outputs remain beside their source files and are not added to the library. Empty results are not saved.
- **Orukeet** model option for batch and CLI transcription using the Native F16 model (~1.30 GB) and native Windows CPU or NVIDIA CUDA runtime. Auto attempts CUDA and falls back to CPU when unavailable; setup and fallback are logged. Select the device in Settings or with CLI `--device`.
- **Cohere Nano** model option (Cohere Transcribe 2 Nano, 450M, Apache-2.0, word timestamps) for batch, CLI, and Record on the transcribe.cpp v0.6.0 native ggml runtime — no PyTorch. Pinned Q8_0 GGUF (~528 MB) plus CPU (~18 MB) and optional NVIDIA CUDA (~260 MB) runtime archives, and the CUDA 12 runtime its `ggml-cuda.dll` needs (two pinned NVIDIA wheels, ~557 MB, whose three DLLs keep ~736 MB on disk with their license files in `.tools/runtimes/cohere/cuda-deps`), all downloaded once, hash-verified, and run in an isolated worker with Auto CUDA→CPU fallback. A first CPU-only run downloads ~546 MB; a first GPU run ~1.36 GB. CLI: `--model cohere-nano --device cpu|cuda|auto`.
- **Persistent settings** — save model, native device, microphone, Whisper prompt, and VTT preferences in `app-data/` beside the app. Folder-specific video track choices remain per-session.
- **Whisper prompt hints** — supply an optional content hint in Settings; warnings flag keyword-list hints and very long prompts. Prompt hints and hotwords apply only to Whisper.
- **Live batch progress** — stream engine output into the log and show intra-file progress, elapsed audio and estimated remaining time where available.
- **Live input meter** — a level bar beside the recording timer shows incoming microphone audio (green, amber when loud, red near clipping), and a status hint appears when the selected microphone delivers no signal for three seconds.

### Changed
- **Nilvarcus style restyle** — the GUI now follows the Nilvarcus Teleprompter visual language: pure black stages, white type, Nilvarcus Red accent, and 0px geometry throughout. Inter and DM Mono are bundled with system fallbacks. Record, Library, Batch, and Settings are restyled; behavior, copy, layout, and persistence are unchanged.
- **Simplified GUI** — separate Record, Library, and Batch tabs and a Settings window replace the crowded main window. Batch transcription, track selection, cancellation, and output behavior remain available.
- **Record follows the Batch model** — a recording is transcribed with the model currently selected in Batch (Large-v3, Turbo, Orukeet, or Cohere Nano) and the shared device, instead of always using Orukeet.
- **Content-neutral Whisper prompt** — the default style anchor no longer includes a gameplay-specific hint; prompt composition is shared by the GUI and CLI.
- **Portable privacy** — microphone transcripts and settings are stored as plaintext in `app-data/`. Audio is kept temporarily for transcription or retry, then normally deleted; a crash or forced exit can leave temporary WAV files behind.
- **Orukeet setup** — first use downloads the F16 model and required runtime; subsequent runs can work offline. Existing Q8 caches are not used, but installed native runtimes can be reused. Existing selected-track TXT/VTT outputs are still skipped across model changes; delete them or use CLI `--force` to regenerate.
- **Packaging and source setup** — bundle PortAudio for microphone capture and install `sounddevice` for source builds. Source use supports Python 3.10+; the packaged executable includes Orukeet modules and asset manifests.
- **Microphone limit feedback** — a take that reaches the recording cap states the limit and keeps the timer on the take's full length instead of its last live tick.

### Fixed
- **Orukeet overlapping timestamps** — a recording is no longer failed with "Orukeet returned out-of-order segment timestamps". Word timings that overlap at a sentence break, or that round across a chunk join, are trimmed to the previous segment's end or merged into it when entirely inside it, and the number of adjustments is reported in the status line.

### Packaging
- Release asset: `release/1.0.2/Transcribe_GUI-1.0.2.zip` — contains `Transcribe_GUI.exe` (96.36 MB unpacked, SHA256 `58A8AF4CA1DCB17E7493109E166FF814300E5B4B99DCD2809FFA21DC10389E70`); zip SHA256 `217998C1C400402F7A4D2DF5117F22F47C3C222D35EA05FB53A22702B7E8C5F5`. Checksum: `release/1.0.2/Transcribe_GUI-1.0.2.zip.sha256` (`sha256sum -c` format). Repo-local only (`release/` is gitignored); publish via GitHub Releases.

[1.0.2]: https://github.com/Nilvarcus/Nilvarcus-Portable-Transcriber/releases/tag/v1.0.2

## [1.0.0] - 2026-08-24

Initial public release of **Portable WAV/Media Transcriber** — one-click local transcription via `faster-whisper`.

### Added
- **Dark suite GUI** (`Transcribe_GUI.exe` / `transcribe_gui.pyw`, 700×540, `customtkinter`) — Folder picker, model toggle (Large-v3 best ~3GB / Turbo fast ~1.6GB), `Also write .vtt`, video **Audio track** dropdown (defaults to Stream 3 / Track 4 — DaVinci VO convention, probed via PyAV), progress bar + counter (`3 / 13 — file.wav`), smart-follow log, Cancel/Open folder. No console window.
- **One-click batch** (`Transcribe_WAVs.bat` + `transcribe_wav.py`) — drop beside media and double-click; auto bootstraps portable `ffmpeg` to `.tools/`, deps to `.venv`, models to `%USERPROFILE%\.cache\huggingface` (offline next runs).
- **Video-aware engine** (`transcribe_wav.py`) — extracts one audio track via `ffmpeg -map 0:a:N` (16k mono), clamps OOR streams, writes suffixed outputs (`video_s4.txt`) to avoid collisions; top-level scan only, skips existing `.txt`, per-file error never aborts batch.
- **Whisper pipeline** — `faster-whisper` auto compute `cuda float16 → cuda int8_float16 → cpu int8`, Silero VAD, hallucination/repeat/fragment filters + style-anchor retry.
- **Outputs** — one `.txt` per file beside source, optional `.vtt` (`WEBVTT HH:MM:SS.mmm -->`) via GUI checkbox / `--vtt`.
- **CLI flags** — `--model`, `--stream N` (`-1` = Auto), `--compute auto`, `--prompt`/`--terms`, `--force`, `--no-vad`, etc.
- **Build** — `Transcribe_GUI.spec` (bundles `customtkinter` + `silero_vad_v6.onnx`) + `build_exe.bat` → `dist/Transcribe_GUI.exe` (~94MB, `--noconsole`).
- **Docs** — lean `README.md` with hero screenshot (`App-Picture.png`), `doc/overview.md`, `doc/user-guide.md`, `doc/architecture.md`, `doc/troubleshooting.md`.
- **Tests** — fixtures in `tests/` (`R02-004_00-00-04*.wav`).

### Changed
- `README.md` rewritten from ~140 → 31 lines: hero image on top, 3-step Quick start, Requirements + Notes, links to `doc/` for full detail.

### Packaging
- Release asset: `release/1.0.0/Transcribe_GUI-1.0.0.zip` — contains `Transcribe_GUI.exe` (93.74 MB unpacked, SHA256 `392D6A8AAC394FD065CDEA9E7DD2636DFCE54C0B2EAC2E8367240C735DBD5567`). Repo-local only (`release/` is gitignored); publish via GitHub Releases.
- `.gitignore` — expanded to cover `.venv/`, `.tools/`, `dist/`, `build/`, caches (`.pytest_cache/` etc.), OS/editor files, `nul` accident file, and media/transcript outputs (`*.wav`/`*.mp4`/`*.vtt` with `!tests/*.wav` re-allow).

[1.0.0]: https://github.com/Nilvarcus/Nilvarcus-Portable-Transcriber/releases/tag/v1.0.0

## [1.0.1] - 2026-10-14

### Fixed
- **No more re-transcribing finished files** — the GUI worker checked only the plain `video.txt` name while the engine writes `video_s4.txt` (+ `video_s4.vtt`) for non-default tracks of multi-stream containers (Track 4 is the GUI default), so those videos re-transcribed on every run. Skip logic now lives in one shared, track-aware resolver (`output_paths` / `existing_output` / `filter_pending` in `transcribe_wav.py`) used by both the GUI and the CLI — the skip name always equals the write name.
- **`.vtt` counts as done** — a file is skipped if its `.txt` **or** `.vtt` output already exists (previously `.vtt` was never considered). CLI `--force` still bypasses both.
- **Skip before model load** — partitioning happens before ffmpeg/model setup: a folder where every file already has outputs finishes instantly ("All N file(s) already have outputs") without loading the 3GB model (GUI and CLI).
- **Reverted** an uncommitted change that had removed the documented `_sN` output suffix (contradicted the docs and left existing `_sN` outputs invisible to skip checks).
- Track switching still works: skipping checks only the *selected* track's names, so a `video_s4.txt` (Track 4) doesn't block re-running for Track 2 into `video_s2.txt`.

### Packaging
- Release asset: `release/1.0.1/Transcribe_GUI-1.0.1.zip` — contains `Transcribe_GUI.exe` (93.74 MB unpacked, SHA256 `5F660F8EFCE5F3CAB992A94FE1AA0DC850E20A67A9C6D019410C30A927550D32`). Repo-local only (`release/` is gitignored); publish via GitHub Releases.
