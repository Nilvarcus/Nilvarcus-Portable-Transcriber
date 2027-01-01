"""
Portable WAV/Media Transcriber - fork of whisper-transcriber
Faster-whisper (large-v3 / turbo), Silero VAD, style-anchor, hallucination filters.
Handles audio files directly and video containers (.mp4/.mov/.mkv/.webm) by
extracting a selectable audio track via ffmpeg (-map 0:a:N).
Writes one .txt per input beside the source file (suffixed _sN when a
non-default track of a multi-track container is transcribed). No .vtt by default.
Forked from C:\\Users\\Nilva\\.agents\\skills\\whisper-transcriber\\scripts\\transcribe.py
"""
import os
import sys
import argparse
import tempfile
import subprocess
import io
import numpy as np

# Windowed PyInstaller exe (console=False) has sys.stdout == None — plain print() would crash.
# Provide a dummy so the engine can be imported/called from the GUI without a console.
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

MODEL_NAME       = "large-v3"
COMPUTE_TYPE     = "float16"
FALLBACK_COMPUTE = "int8_float16"
LANGUAGE         = "en"
# Native ggml engines: loaded via isolated workers, ignore Whisper-only options.
NATIVE_MODELS    = {"orukeet", "cohere-nano"}
NATIVE_LABELS    = {"orukeet": "Orukeet", "cohere-nano": "Cohere Nano"}
AUDIO_EXTS       = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac")
VIDEO_EXTS       = (".mp4", ".mov", ".mkv", ".webm")
MEDIA_EXTS       = AUDIO_EXTS + VIDEO_EXTS
DEFAULT_STREAM   = 3   # 0-based audio ordinal; 3 = "Track 4" (DaVinci VO workflow)
TARGET_SR        = 16000
# Style/formatting anchor only — deliberately content-neutral so every video
# benefits from stable capitalization/punctuation without domain bias.
# Per-run content hints arrive via CLI --prompt or the GUI Prompt field
# (see compose_prompt).
DEFAULT_PROMPT   = ("This is a scripted voiceover with full sentences, "
                    "proper capitalization, and punctuation.")

# ---- audio extraction (compressed audio & video containers; .wav goes direct) ----
def extract_audio_ffmpeg(input_path, out_path, duration=None, stream_index=None):
    cmd = ["ffmpeg", "-y", "-i", input_path]
    if stream_index is not None:
        cmd += ["-map", f"0:a:{stream_index}"]
    if duration:
        cmd += ["-t", str(duration)]
    cmd += ["-vn", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(TARGET_SR), out_path]
    subprocess.run(cmd, capture_output=True, text=True)
    return os.path.exists(out_path) and os.path.getsize(out_path) > 1000

def probe_audio_streams(input_path):
    """
    Enumerate audio streams of a container using PyAV (already a dependency,
    no ffprobe parsing needed). Returns a list of dicts:
      {"index": ordinal, "codec": str, "channels": int, "language": str, "title": str}
    Empty list if the file cannot be opened/probed.
    """
    try:
        import av
        container = av.open(input_path)
        streams = []
        for i, s in enumerate(container.streams.audio):
            codec, channels = "audio", 0
            try:
                if s.codec_context:
                    codec = s.codec_context.name or codec
                    channels = s.codec_context.channels or 0
            except Exception:
                pass
            language, title = "", ""
            for md in (getattr(s, "tags", None) or {}, getattr(s, "metadata", None) or {}):
                try:
                    language = language or str(md.get("language") or "")
                    title = title or str(md.get("title") or "")
                except Exception:
                    pass
            streams.append({"index": i, "codec": codec, "channels": channels,
                            "language": language.strip(), "title": title.strip()})
        container.close()
        return streams
    except Exception:
        return []

def describe_stream(info):
    parts = [info.get("codec") or "audio"]
    ch = info.get("channels") or 0
    if ch == 1:
        parts.append("mono")
    elif ch > 1:
        parts.append(f"{ch}ch")
    if info.get("language"):
        parts.append(f"[{info['language']}]")
    if info.get("title"):
        parts.append(f"'{info['title']}'")
    return " ".join(parts)

def resolve_track(input_path, stream_index):
    """
    Resolve which audio stream to extract and what the output base name is.
    Returns (streams, effective_index, output_base):
      streams          probe_audio_streams() result ([] for .wav or probe failure)
      effective_index  ordinal passed to ffmpeg as -map 0:a:N (None = container default)
      output_base      path without extension; suffixed _sN when a non-default track
                       of a multi-stream container was requested (prevents .txt collisions)
    """
    base = os.path.splitext(input_path)[0]
    if input_path.lower().endswith(".wav"):
        return [], None, base
    streams = probe_audio_streams(input_path)
    n = len(streams)
    eff = stream_index
    if eff is not None:
        if eff < 0:
            eff = None
        elif n > 0 and eff >= n:
            print(f"  NOTE: requested stream {eff} but file has {n} audio stream(s) - using stream {n-1} (Track {n})")
            eff = n - 1
    out_base = base
    if n > 1 and eff not in (None, 0):
        out_base = f"{base}_s{eff + 1}"
    return streams, eff, out_base

def output_paths(input_path, stream_index):
    """
    Single source of truth for where transcribe_file will write this input's
    outputs. Calls resolve_track() so the skip-check name always equals the
    write name — including the _sN suffix for non-default tracks of
    multi-stream containers (and out-of-range clamping).
    Returns (txt_path, vtt_path).
    """
    _, _, out_base = resolve_track(input_path, stream_index)
    return out_base + ".txt", out_base + ".vtt"

def existing_output(input_path, stream_index):
    """
    Return the path of an already-existing transcript output for this input
    (.txt OR .vtt counts as done), or None if the file still needs one.
    Checks the resolved (possibly _sN-suffixed) name for the selected track,
    so a different track's output never masks the selected track.
    """
    txt_path, vtt_path = output_paths(input_path, stream_index)
    if os.path.exists(txt_path):
        return txt_path
    return vtt_path if os.path.exists(vtt_path) else None

def filter_pending(files, stream_index, force=False):
    """
    Partition a media-file list into (pending, skipped) for batch processing.
    pending  list of files that still need transcription
    skipped  list of (file, existing_output_path) pairs whose transcript
             output already exists on disk. force=True treats every file as pending.
    """
    pending, skipped = [], []
    for f in files:
        found = None if force else existing_output(f, stream_index)
        if found is None:
            pending.append(f)
        else:
            skipped.append((f, found))
    return pending, skipped

def get_duration(path):
    try:
        import av
        container = av.open(path)
        duration = float(container.duration) / av.time_base if container.duration else 0
        if duration <= 0:
            for s in container.streams.audio:
                if s.duration:
                    duration = float(s.duration * s.time_base)
                    break
        container.close()
        return duration
    except Exception:
        return 0

_HALLUCINATION_PATTERNS = {
    "thank you", "thank you.", "thanks.", "thank you so much.",
    "thanks for watching.", "thanks for watching!",
    "thank you for watching.", "thank you for watching!",
    "please subscribe.", "subscribe.",
    "like and subscribe.", "like and subscribe!",
    "see you next time.", "see you in the next video.",
    "bye.", "bye bye.", "goodbye.",
    "you", "you.", "...", "",
}

def filter_hallucinations(segments):
    filtered = []
    for seg in segments:
        text = seg["text"].strip().lower()
        if text in _HALLUCINATION_PATTERNS:
            continue
        words = text.split()
        if len(words) >= 3 and len(set(words)) == 1:
            continue
        filtered.append(seg)
    return filtered

def filter_repeat_loops(segments, threshold=2):
    if not segments:
        return segments
    cleaned = [segments[0]]
    prev_texts = [segments[0]["text"].strip().lower()]
    for seg in segments[1:]:
        text = seg["text"].strip().lower()
        duration = seg["end"] - seg["start"]
        if len(prev_texts) >= threshold:
            recent = prev_texts[-threshold:]
            if all(p == text for p in recent):
                continue
        if prev_texts and duration < 1.0 and text == prev_texts[-1]:
            continue
        cleaned.append(seg)
        prev_texts.append(text)
    return cleaned

def filter_fragments(segments, min_duration=0.5, min_words=2, logprob_cutoff=-1.0, no_speech_cutoff=0.6):
    kept = []
    for seg in segments:
        duration = seg["end"] - seg["start"]
        word_count = len(seg["text"].strip().split())
        if duration < min_duration and word_count < min_words:
            low_conf = (seg.get("avg_logprob", 0) < logprob_cutoff or seg.get("no_speech_prob", 0) > no_speech_cutoff)
            if low_conf:
                continue
        kept.append(seg)
    return kept

def _style_collapsed(segments, min_words=100):
    text = " ".join(s["text"] for s in segments).strip()
    words = text.split()
    if len(words) < min_words:
        return False
    sentence_punct = sum(text.count(p) for p in (".", "?", "!"))
    punct_ratio = sentence_punct / len(words)
    lowercase_starts = sum(1 for s in segments if s["text"].strip()[:1].islower())
    lowercase_ratio = lowercase_starts / max(1, len(segments))
    return punct_ratio < 0.005 and lowercase_ratio > 0.8

def _looks_like_keyword_list(prompt):
    if any(p in prompt for p in ".!?"):
        return False
    return "," in prompt

def compose_prompt(user_prompt=None, use_anchor=True):
    """
    Single source of truth for prompt composition (used by CLI and GUI).

    DEFAULT_PROMPT is a content-neutral style anchor; a per-run content hint
    is appended to it (use_anchor=False keeps only the hint). Returns:
      (prompt, user_prompt_clean, warnings)
      prompt            string to pass as initial_prompt
                        (None when the anchor is off and no hint is given)
      user_prompt_clean stripped hint or None - pass this separately to
                        transcribe_file so style-collapse retry can prepend
                        the anchor to the hint
      warnings          human-readable notes to print/log
    """
    warnings = []
    hint = (user_prompt or "").strip()
    if not hint:
        return (DEFAULT_PROMPT if use_anchor else None), None, warnings
    if _looks_like_keyword_list(hint):
        warnings.append("Prompt looks like a keyword list - jargon glossaries work better via --terms / hotwords.")
    prompt = f"{DEFAULT_PROMPT} {hint}" if use_anchor else hint
    if len(prompt) > 600:
        warnings.append(f"Prompt is long ({len(prompt)} chars) - Whisper conditions on only the last ~224 prompt tokens, so it may be partially truncated.")
    return prompt, hint, warnings

def _collect_segments(segments_gen, on_progress=None, total_duration=0):
    """
    Drain a segment generator into plain dicts. When on_progress is given and
    total_duration > 0, call on_progress(max_end_so_far) per segment - audio
    seconds transcribed so far, monotone-clamped to the total duration (VAD
    chunks can regress end times). Used to drive live intra-file progress.
    """
    collected = []
    max_end = 0.0
    report = on_progress is not None and total_duration and total_duration > 0
    for seg in segments_gen:
        collected.append({"start": seg.start, "end": seg.end, "text": seg.text,
                          "avg_logprob": seg.avg_logprob, "no_speech_prob": seg.no_speech_prob})
        try:
            end = float(seg.end)
        except (TypeError, ValueError):
            end = 0.0
        if end > max_end:
            max_end = end
        if report:
            on_progress(min(max_end, total_duration))
    return collected

def write_txt(segments, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(seg["text"].strip() + "\n")

def _format_vtt_time(seconds):
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    # handle rounding overflow (e.g. 59.9995 -> 60.000)
    if millis == 1000:
        millis = 0
        secs += 1
        if secs == 60:
            secs = 0
            minutes += 1
            if minutes == 60:
                minutes = 0
                hours += 1
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"

def write_vtt(segments, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for seg in segments:
            text = seg["text"].strip()
            if not text:
                continue
            start = _format_vtt_time(seg["start"])
            end = _format_vtt_time(seg["end"])
            f.write(f"{start} --> {end}\n")
            f.write(f"{text}\n\n")

def _is_oom(error):
    msg = str(error).lower()
    return "out of memory" in msg or ("cuda" in msg and "error" in msg)

def load_model(model_name, compute_type, *, device="auto", app_dir=None, setup_status=None):
    model_key = model_name.lower()
    if model_key == "orukeet":
        if compute_type != "auto":
            raise ValueError("Orukeet does not support --compute; use --device instead")
        from orukeet_backend import OrukeetBackend
        return OrukeetBackend(device=device, app_dir=app_dir, status_callback=setup_status), "orukeet"
    if model_key == "cohere-nano":
        if compute_type != "auto":
            raise ValueError("Cohere Nano does not support --compute; use --device instead")
        from cohere_backend import CohereBackend
        return CohereBackend(device=device, app_dir=app_dir, status_callback=setup_status), "cohere-nano"
    if device != "auto":
        raise ValueError("--device is only supported for Orukeet/Cohere Nano; use --compute for Whisper")
    from faster_whisper import WhisperModel
    if compute_type == "auto":
        for device, compute in [("cuda", "float16"), ("cuda", "int8_float16"), ("cpu", "int8")]:
            try:
                print(f"  Trying {device} {compute}...")
                m = WhisperModel(model_name, device=device, compute_type=compute)
                print(f"  Model: {model_name}  Device: {device.upper()}  Compute: {compute}")
                return m, compute
            except Exception as e:
                msg = str(e).lower()
                if "cuda" in msg or "out of memory" in msg or "cublas" in msg or "device" in msg:
                    print(f"  {device} {compute} not available: {e}")
                    continue
                raise
        raise RuntimeError("Failed to load model on any device")
    device = "cpu" if compute_type in ("int8", "float32") else "cuda"
    print(f"  Model: {model_name}  Device: {device.upper()}  Compute: {compute_type}")
    try:
        m = WhisperModel(model_name, device=device, compute_type=compute_type)
        return m, compute_type
    except Exception as e:
        if device == "cuda" and compute_type != FALLBACK_COMPUTE and _is_oom(e):
            print(f"  WARNING: GPU load failed: {e}")
            print(f"  Retrying with {FALLBACK_COMPUTE}...")
            m = WhisperModel(model_name, device=device, compute_type=FALLBACK_COMPUTE)
            return m, FALLBACK_COMPUTE
        raise

def _build_transcribe_kwargs(prompt, terms, use_vad, log_progress=True):
    kwargs = dict(language=LANGUAGE, condition_on_previous_text=True, beam_size=5, best_of=5,
                  no_speech_threshold=0.6, log_prob_threshold=-0.7, compression_ratio_threshold=2.0, log_progress=log_progress)
    if prompt:
        kwargs["initial_prompt"] = prompt
    if terms:
        kwargs["hotwords"] = terms
    if use_vad:
        kwargs["vad_filter"] = True
        kwargs["vad_parameters"] = dict(min_speech_duration_ms=250, min_silence_duration_ms=1000, speech_pad_ms=400)
    return kwargs

def transcribe_file(input_path, model, compute_used, prompt=None, user_prompt=None, terms=None, use_vad=True, style_retry=True, write_vtt_flag=False, stream_index=DEFAULT_STREAM, progress_callback=None, log_progress=True):
    base_name = os.path.basename(input_path)
    dir_name = os.path.dirname(input_path) or "."
    is_wav = input_path.lower().endswith(".wav")
    streams, eff_stream, out_base_full = resolve_track(input_path, stream_index)
    output_name = os.path.basename(out_base_full)   # basename only; joined onto dir_name below
    if len(streams) > 1:
        chosen = streams[eff_stream] if eff_stream is not None else None
        if chosen:
            print(f"  Audio track: stream {eff_stream} (Track {eff_stream + 1}) of {len(streams)} - {describe_stream(chosen)}")
        else:
            print(f"  Audio track: container default of {len(streams)} streams")
    print(f"\n{'='*60}\n  Transcribing: {base_name}\n{'='*60}")
    dur = get_duration(input_path)
    if dur > 0:
        print(f"  Duration: {int(dur//60)}m {int(dur%60)}s")
    temp_path = None
    try:
        if is_wav:
            transcribe_path = input_path
        else:
            print("  Extracting audio via ffmpeg...")
            tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            temp_path = tmp.name
            tmp.close()
            extracted = extract_audio_ffmpeg(input_path, temp_path, stream_index=eff_stream)
            if not extracted and eff_stream is not None:
                print(f"  WARNING: could not map stream {eff_stream} - retrying with default audio track")
                extracted = extract_audio_ffmpeg(input_path, temp_path)
                if extracted:
                    # Name must reflect the track actually transcribed
                    output_name = os.path.splitext(base_name)[0]
            if not extracted:
                print("  ERROR: Failed to extract audio")
                return False
            transcribe_path = temp_path
        if compute_used in NATIVE_MODELS:
            print(f"  Transcribing with {NATIVE_LABELS.get(compute_used, compute_used)}...")
            segments = model.transcribe(transcribe_path, progress_callback=progress_callback)
            txt_path = os.path.join(dir_name, f"{output_name}.txt")
            write_txt(segments, txt_path)
            print(f"\n  DONE: {len(segments)} segments")
            print(f"  TXT: {txt_path}")
            if write_vtt_flag:
                vtt_path = os.path.join(dir_name, f"{output_name}.vtt")
                write_vtt(segments, vtt_path)
                print(f"  VTT: {vtt_path}")
            return True
        print(f"  Prompt: {prompt!r}")
        print(f"  Terms: {terms!r}" if terms else "  Terms: (none)")
        print(f"  VAD: {'on' if use_vad else 'off'}")
        print("  Transcribing...")
        kwargs = _build_transcribe_kwargs(prompt, terms, use_vad, log_progress)
        segments_gen, info = model.transcribe(transcribe_path, **kwargs)
        total_duration = getattr(info, "duration", 0) or 0
        if not total_duration or total_duration <= 0:
            total_duration = get_duration(transcribe_path)
        if progress_callback and total_duration > 0:
            def report(done_seconds, _total=total_duration):
                progress_callback(done_seconds, _total)
        else:
            report = None
        segments = _collect_segments(segments_gen, report, total_duration)
        if style_retry and _style_collapsed(segments):
            if prompt and prompt.startswith(DEFAULT_PROMPT):
                print("\n  WARNING: Style collapse detected despite anchor - keeping output.")
            else:
                retry_prompt = DEFAULT_PROMPT
                if user_prompt and not _looks_like_keyword_list(user_prompt):
                    retry_prompt = f"{DEFAULT_PROMPT} {user_prompt}"
                print(f"\n  WARNING: Style collapse, retrying with anchor: {retry_prompt!r}")
                kwargs = _build_transcribe_kwargs(retry_prompt, terms, use_vad, log_progress)
                segments_gen, info = model.transcribe(transcribe_path, **kwargs)
                segments = _collect_segments(segments_gen, report, total_duration)
                if _style_collapsed(segments):
                    print("  WARNING: Retry did not recover - keeping output.")
        if not segments:
            print("  ERROR: No segments produced.")
            return False
        segments = filter_hallucinations(segments)
        segments = filter_repeat_loops(segments)
        segments = filter_fragments(segments)
        if not segments:
            print("  WARNING: All segments filtered, writing empty txt")
            segments = []
        txt_path = os.path.join(dir_name, f"{output_name}.txt")
        write_txt(segments, txt_path)
        print(f"\n  DONE: {len(segments)} segments")
        print(f"  TXT: {txt_path}")
        if write_vtt_flag:
            vtt_path = os.path.join(dir_name, f"{output_name}.vtt")
            write_vtt(segments, vtt_path)
            print(f"  VTT: {vtt_path}")
        return True
    except Exception as e:
        print(f"  ERROR: {e}")
        import traceback; traceback.print_exc()
        return False
    finally:
        if temp_path and os.path.exists(temp_path):
            try: os.remove(temp_path)
            except: pass

def transcribe_audio_segments(model, compute_used, audio_path, *, prompt=None, user_prompt=None,
                              progress_callback=None, use_vad=True):
    """
    Transcribe one audio file to a list of segment dicts without writing any
    output files — the shared entry point Record mode uses for the take it
    just captured. Native engines (Orukeet, Cohere Nano) call their backend
    directly; Whisper runs the same kwargs, live progress and hallucination/
    repeat/fragment filters as transcribe_file, deliberately without the
    style-collapse retry (short takes rarely benefit and retries double the
    latency of the Record UI). user_prompt is only used as a fallback prompt
    when prompt is None.
    """
    if compute_used in NATIVE_MODELS:
        return model.transcribe(audio_path, progress_callback=progress_callback)
    if prompt is None and user_prompt:
        prompt = user_prompt
    kwargs = _build_transcribe_kwargs(prompt, None, use_vad, log_progress=False)
    segments_gen, info = model.transcribe(audio_path, **kwargs)
    total_duration = getattr(info, "duration", 0) or 0
    if not total_duration or total_duration <= 0:
        total_duration = get_duration(audio_path)
    if progress_callback and total_duration > 0:
        def report(done_seconds, _total=total_duration):
            progress_callback(done_seconds, _total)
    else:
        report = None
    segments = _collect_segments(segments_gen, report, total_duration)
    segments = filter_hallucinations(segments)
    segments = filter_repeat_loops(segments)
    segments = filter_fragments(segments)
    return segments

def main():
    parser = argparse.ArgumentParser(description="Portable WAV Transcriber (faster-whisper, audio-only)")
    parser.add_argument("path", nargs="?", default=".", help="File or directory to transcribe")
    parser.add_argument("--model", type=str, default=MODEL_NAME, help="Model: large-v3, turbo, orukeet, cohere-nano, ... (default: large-v3)")
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto", help="Orukeet/Cohere Nano device (default: auto)")
    parser.add_argument("--stream", type=int, default=DEFAULT_STREAM, help="Audio track ordinal for multi-track containers, 0-based (default: 3 = Track 4); -1 = container default")
    parser.add_argument("--compute", type=str, default="auto", help="Compute type: auto, float16, int8_float16, int8, float32 (default: auto)")
    parser.add_argument("--prompt", type=str, default=None, help="Extra prompt sentence appended to style anchor")
    parser.add_argument("--no-default-prompt", action="store_true", help="Disable built-in style anchor")
    parser.add_argument("--terms", type=str, default=None, help="Hotwords comma-separated")
    parser.add_argument("--no-vad", action="store_true", help="Disable Silero VAD")
    parser.add_argument("--no-style-retry", action="store_true", help="Disable style-collapse retry")
    parser.add_argument("--force", action="store_true", help="Re-transcribe even if a .txt or .vtt output already exists (skips it by default)")
    parser.add_argument("--vtt", action="store_true", help="Also write .vtt subtitles beside each .txt")
    args = parser.parse_args()
    model_key = args.model.lower()
    if model_key in NATIVE_MODELS and args.compute != "auto":
        parser.error("--compute is only supported for Whisper; use --device for Orukeet/Cohere Nano")
    if model_key not in NATIVE_MODELS and args.device != "auto":
        parser.error("--device is only supported for Orukeet/Cohere Nano; use --compute for Whisper")
    path = args.path
    if not os.path.exists(path):
        print(f"Path not found: {path}")
        sys.exit(1)
    if model_key in NATIVE_MODELS:
        if args.prompt is not None or args.terms is not None or args.no_default_prompt or args.no_vad or args.no_style_retry:
            label = NATIVE_LABELS.get(model_key, model_key)
            print(f"WARNING: Whisper prompt, hotword, VAD and style-retry options are ignored by {label}.")
        prompt, user_prompt = None, None
    else:
        prompt, user_prompt, prompt_warnings = compose_prompt(args.prompt, use_anchor=not args.no_default_prompt)
        for w in prompt_warnings:
            print(f"WARNING: {w}")
    files = []
    if os.path.isdir(path):
        for f in sorted(os.listdir(path)):
            if f.lower().endswith(MEDIA_EXTS):
                files.append(os.path.join(path, f))
    elif os.path.isfile(path):
        files.append(path)
    if not files:
        print("No media files found.")
        return
    # Partition before loading the model so a folder with nothing to do
    # exits fast (no model load) and skip names track the write names.
    pending, skipped = filter_pending(files, args.stream, force=args.force)
    for p, found in skipped:
        print(f"SKIPPED (exists): {os.path.basename(p)} - {os.path.basename(found)}")
    if not pending:
        print(f"All {len(files)} file(s) already have outputs - nothing to transcribe (use --force to redo).")
        return
    print(f"Found {len(pending)} file(s) to transcribe.")
    print(f"Loading {NATIVE_LABELS.get(model_key, 'faster-whisper')} model...")
    app_dir = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, 'frozen', False) else __file__))
    model, compute_used = load_model(args.model, args.compute, device=args.device, app_dir=app_dir, setup_status=print)
    success = 0
    failed = 0
    try:
        for p in pending:
            if transcribe_file(p, model, compute_used, prompt=prompt, user_prompt=user_prompt, terms=args.terms, use_vad=not args.no_vad, style_retry=not args.no_style_retry, write_vtt_flag=args.vtt, stream_index=args.stream):
                success += 1
            else:
                failed += 1
    finally:
        if compute_used in NATIVE_MODELS:
            model.close()
    print(f"\nFinished: {success} transcribed, {len(skipped)} skipped, {failed} failed out of {len(files)}.")

if __name__ == "__main__":
    main()
