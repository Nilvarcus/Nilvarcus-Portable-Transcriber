# Portable WAV/Media Transcriber — Docs

> Turn a folder of `.wav`/`.mp4` into `.txt` (+ optional `.vtt`) with one click. Local Whisper or Orukeet transcription, dark suite shell shared with **Clickable Timestamp Recorder**.

**30-sec pitch:** Drop the exe/bat beside media → pick `Large-v3`, `Turbo`, or `Orukeet` + audio track → `Transcribe` → each file gets a same-name `.txt` beside it. First run auto-downloads `ffmpeg (~80MB)` to `.tools/` and the selected model and runtime; Orukeet's Native F16 model is ~1.30 GB and supports CPU or NVIDIA CUDA. Once installed, required assets can be reused offline.

- [Overview](overview.md) — who it's for, what it does, limits
- [User Guide](user-guide.md) — GUI + batch walkthrough with screenshots
- [Architecture](architecture.md) — 3 boxes + how a file becomes text
- [Troubleshooting](troubleshooting.md) — fixes for 90% of hiccups
- [UX Design](UX-DESIGN.md) — target Teleprompter visual language (CustomTkinter translation)
- [UX Audit](UX-AUDIT.md) — current GUI appearance vs target gap register
- [UI Restyle Plan](UX-RESTYLE-PLAN.md) — phased implementation plan for the restyle

Related: `../README.md` (shipping), `../transcribe_gui.pyw` (CTk shell), `../transcribe_wav.py` (engine), `../Transcribe_GUI.spec` (PyInstaller).

![Restyled Batch workspace](../App-Picture.png)
