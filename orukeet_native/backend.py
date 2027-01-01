"""Orukeet installation, process isolation, and timestamped transcription."""
import json
import math
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from multiprocessing.connection import Listener

from . import install


class _Worker:
    # Cohere's worker subclasses these hooks; keep them the single source of
    # the re-exec flag, module target and pipe name prefix.
    reexec_flag = '--orukeet-worker'
    module = 'orukeet_native.worker'
    pipe_prefix = 'orukeet-'

    def __init__(self):
        self.process = None
        self.connection = None
        self.lock = threading.Lock()
        self._serial = 0
        self._temp = None
        key = secrets.token_bytes(32)
        family = 'AF_PIPE' if sys.platform == 'win32' else 'AF_UNIX'
        if family == 'AF_PIPE':
            address = '\\\\.\\pipe\\' + self.pipe_prefix + secrets.token_hex(24)
        else:
            self._temp = tempfile.TemporaryDirectory(prefix=self.pipe_prefix + 'pipe-')
            address = str(Path(self._temp.name) / 'worker.sock')
        self.listener = Listener(address, family=family, authkey=key)
        replies = queue.Queue()

        def accept():
            try:
                replies.put((self.listener.accept(), None))
            except Exception as exc:
                replies.put((None, exc))

        threading.Thread(target=accept, daemon=True).start()
        read_fd = write_fd = None
        try:
            read_fd, write_fd = os.pipe()
            if sys.platform == 'win32':
                import msvcrt
                handle = msvcrt.get_osfhandle(read_fd)
                os.set_handle_inheritable(handle, True)
                startup = subprocess.STARTUPINFO()
                startup.lpAttributeList = {'handle_list': [handle]}
                extra = {'startupinfo': startup, 'close_fds': True}
            else:
                handle = read_fd
                extra = {'pass_fds': (read_fd,)}
            command = ([sys.executable, self.reexec_flag] if getattr(sys, 'frozen', False)
                       else [sys.executable, '-u', '-m', self.module])
            command += ['--family', family, '--address', address, '--auth-handle', str(handle)]
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                cwd=str(Path(__file__).resolve().parent.parent),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **extra)
            os.close(read_fd)
            read_fd = None
            with os.fdopen(write_fd, 'wb') as pipe:
                write_fd = None
                pipe.write(key)
            deadline = time.monotonic() + 300
            while True:
                try:
                    conn, error = replies.get(timeout=.1)
                    break
                except queue.Empty:
                    if self.process.poll() is not None:
                        raise RuntimeError('Speech worker exited during startup')
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Speech worker startup timed out')
            if error:
                raise RuntimeError('Worker authentication failed') from error
            self.connection = conn
        except BaseException:
            self.close()
            raise
        finally:
            for fd in (read_fd, write_fd):
                if fd is not None:
                    os.close(fd)

    def request(self, op, **payload):
        with self.lock:
            if self.connection is None:
                raise RuntimeError('Worker is closed')
            try:
                self._serial += 1
                request_id = self._serial
                self.connection.send_bytes(json.dumps(dict(id=request_id, op=op, **payload)).encode('utf-8'))
                deadline = time.monotonic() + 300
                while not self.connection.poll(.2):
                    if self.process.poll() is not None:
                        raise RuntimeError('Speech worker exited unexpectedly')
                    if time.monotonic() >= deadline:
                        self.close()
                        raise RuntimeError('Speech worker timed out')
                response = json.loads(self.connection.recv_bytes(64 * 1024 * 1024))
                if response.get('id') != request_id:
                    raise RuntimeError('Speech worker returned an invalid request ID')
            except (EOFError, OSError) as exc:
                raise RuntimeError('Speech worker stopped') from exc
            if 'error' in response:
                raise RuntimeError(response['error'])
            return response['result']

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        self.listener.close()
        if self._temp is not None:
            self._temp.cleanup()
            self._temp = None


def _duration(path):
    import av
    with av.open(str(path)) as container:
        if container.duration:
            return float(container.duration) / av.time_base
        for stream in container.streams.audio:
            if stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
    return 0.0


class OrukeetBackend:
    """Native recognizer. Progress callbacks receive (done_seconds, total_seconds)."""
    def __init__(self, device='auto', app_dir=None, status_callback=None):
        if device not in ('auto', 'cpu', 'cuda', 'metal', 'vulkan'):
            raise ValueError('Invalid Orukeet device')
        self._worker = None
        self._closed = False
        self._lock = threading.Lock()
        self._auto = device == 'auto'
        self.status_callback = status_callback or (lambda message: None)
        base = Path(app_dir) if app_dir is not None else Path.home() / '.portable-wav-transcriber'
        self._cache = base
        self._cache.mkdir(parents=True, exist_ok=True)
        self.status_callback('Installing Orukeet model')
        self._model = install.fetch('f16', self._cache, progress_callback=self.status_callback)
        selected = install.resolve_device(device)
        # Installation failures are setup errors, not reasons to change device.
        cpu_runtime = install.install_runtime('cpu', self._cache, progress_callback=self.status_callback)
        runtime = cpu_runtime if selected == 'cpu' else install.install_runtime(
            selected, self._cache, progress_callback=self.status_callback)
        try:
            self._load(selected, runtime)
        except Exception:
            if not self._auto or selected == 'cpu':
                raise
            self._fallback()

    def _load(self, device, runtime):
        self.status_callback('Loading Orukeet ' + device)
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
        from .audio import windows, SAMPLE_RATE
        import numpy as np
        raw = os.fspath(audio_path)
        if raw.startswith(('\\\\', '//')):
            raise ValueError('Network paths are not supported')
        path = Path(raw)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        total = _duration(path) if progress_callback else 0.0
        with self._lock, tempfile.TemporaryDirectory(prefix='orukeet-audio-') as temp:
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
                        self.status_callback('Orukeet returned a coarse chunk-level timestamp cue')
                    for item in result['segments']:
                        text = item.get('text', '')
                        if not isinstance(text, str):
                            raise ValueError('Orukeet returned invalid segment text')
                        if not text.strip():
                            continue
                        try:
                            start, end = float(item['start']), float(item['end'])
                        except (KeyError, TypeError, ValueError) as exc:
                            raise ValueError('Orukeet returned invalid segment timestamps') from exc
                        if not math.isfinite(start) or not math.isfinite(end) or end < start:
                            raise ValueError('Orukeet returned invalid segment timestamps')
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
                self.status_callback(f'Adjusted {repairs} overlapping Orukeet segment timestamp(s)')
            return segments

    def close(self):
        self._closed = True
        if self._worker is not None:
            self._worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
