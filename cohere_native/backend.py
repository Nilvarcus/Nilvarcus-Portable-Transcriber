"""Cohere Nano installation, process isolation, and timestamped transcription."""
import math
import os
from pathlib import Path
import tempfile
import threading

from orukeet_native.backend import _Worker as _OrukeetWorker

from . import install


class _Worker(_OrukeetWorker):
    reexec_flag = '--cohere-worker'
    module = 'cohere_native.worker'
    pipe_prefix = 'cohere-'


class CohereBackend:
    """Native recognizer. Progress callbacks receive (done_seconds, total_seconds)."""
    def __init__(self, device='auto', app_dir=None, status_callback=None):
        if device not in ('auto', 'cpu', 'cuda'):
            raise ValueError('Invalid Cohere device')
        self._worker = None
        self._closed = False
        self._lock = threading.Lock()
        self._auto = device == 'auto'
        self.status_callback = status_callback or (lambda message: None)
        base = Path(app_dir) if app_dir is not None else Path.home() / '.portable-wav-transcriber'
        self._cache = base
        self._cache.mkdir(parents=True, exist_ok=True)
        self.status_callback('Installing Cohere model')
        self._model = install.fetch(install.MODEL_ARTIFACT, self._cache, progress_callback=self.status_callback)
        selected = install.resolve_device(device)
        # Installation failures are setup errors, not reasons to change device.
        cpu_runtime = install.install_runtime('cpu', self._cache, progress_callback=self.status_callback)
        runtime = cpu_runtime if selected == 'cpu' else install.install_runtime(
            selected, self._cache, progress_callback=self.status_callback)
        if selected == 'cuda':
            # A missing CUDA 12 runtime is a setup error, not a reason to
            # change device: it is raised before the worker is started.
            install.install_cuda_deps(self._cache, progress_callback=self.status_callback)
        try:
            self._load(selected, runtime)
        except Exception:
            if not self._auto or selected == 'cpu':
                raise
            self._fallback()

    def _load(self, device, runtime):
        self.status_callback('Loading Cohere ' + device)
        worker = _Worker()
        try:
            worker.request('load', runtime=str(runtime.resolve()), model=str(self._model.resolve()), device=device)
        except BaseException:
            worker.close()
            raise
        self._worker = worker
        self.device = device

    def _fallback(self):
        if self._closed:
            raise RuntimeError('Backend is closed')
        self.status_callback('Accelerator unavailable; falling back to CPU')
        if self._worker is not None:
            self._worker.close()
            self._worker = None
        runtime = install.install_runtime('cpu', self._cache, progress_callback=self.status_callback)
        self._load('cpu', runtime)

    def transcribe(self, audio_path, progress_callback=None):
        from orukeet_native.audio import windows, SAMPLE_RATE
        import numpy as np
        raw = os.fspath(audio_path)
        if raw.startswith(('\\\\', '//')):
            raise ValueError('Network paths are not supported')
        path = Path(raw)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        total = _duration(path) if progress_callback else 0.0
        with self._lock, tempfile.TemporaryDirectory(prefix='cohere-audio-') as temp:
            if self._closed:
                raise RuntimeError('Backend is closed')
            segments = []
            previous_end = 0.0
            repairs = 0
            chunk_path = Path(temp) / 'audio.f32'
            for offset, samples in windows(str(path)):
                if self._closed:
                    raise RuntimeError('Backend is closed')
                duration = len(samples) / SAMPLE_RATE
                if samples.size and np.max(np.abs(samples)) > .00025:
                    samples.tofile(chunk_path)
                    try:
                        result = self._worker.request('transcribe', audio_path=str(chunk_path))
                    except Exception:
                        if self._closed or not self._auto or self.device == 'cpu':
                            raise
                        self._fallback()
                        result = self._worker.request('transcribe', audio_path=str(chunk_path))
                    if result.get('coarse'):
                        self.status_callback('Cohere returned a coarse chunk-level timestamp cue')
                    for item in result['segments']:
                        text = item.get('text', '')
                        if not isinstance(text, str):
                            raise ValueError('Cohere returned invalid segment text')
                        if not text.strip():
                            continue
                        try:
                            start, end = float(item['start']), float(item['end'])
                        except (KeyError, TypeError, ValueError) as exc:
                            raise ValueError('Cohere returned invalid segment timestamps') from exc
                        if not math.isfinite(start) or not math.isfinite(end) or end < start:
                            raise ValueError('Cohere returned invalid segment timestamps')
                        start = min(max(start, 0.0), duration) + offset
                        end = min(max(end, 0.0), duration) + offset
                        if start < previous_end:
                            # Word-level timings can overlap by a frame at a sentence break, or
                            # round across a window join. Repair instead of failing the whole take.
                            repairs += 1
                            if end <= previous_end:
                                previous = segments[-1]
                                previous['text'] = previous['text'].rstrip() + ' ' + text.lstrip()
                                continue
                            start = previous_end
                        segments.append(dict(item, start=start, end=end))
                        previous_end = end
                if progress_callback:
                    done = offset + duration
                    progress_callback(min(done, total) if total > 0 else done, total)
            if repairs:
                self.status_callback(f'Adjusted {repairs} overlapping Cohere segment timestamp(s)')
            return segments

    def close(self):
        self._closed = True
        if self._worker is not None:
            self._worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _duration(path):
    import av
    with av.open(str(path)) as container:
        if container.duration:
            return float(container.duration) / av.time_base
        for stream in container.streams.audio:
            if stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
    return 0.0
