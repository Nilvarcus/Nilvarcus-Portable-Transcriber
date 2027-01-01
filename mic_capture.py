"""Incremental microphone recording; importing this module does not require sounddevice.

The completion callback runs on the recording thread, never the GUI thread.
"""
from array import array
from dataclasses import dataclass
import os
import sys
import tempfile
import threading
import wave

# Per-take ceiling. Transcription only starts once a take ends, so an uncapped
# recording bounds neither how long the user waits for text nor how large the
# temporary WAV grows in the temp directory.
MAX_DURATION_SECONDS = 1800


class CaptureError(RuntimeError):
    """An actionable microphone capture or device selection error."""


@dataclass(frozen=True)
class InputDevice:
    host_api: str
    name: str
    channels: int
    sample_rate: int
    is_default: bool


@dataclass(frozen=True)
class CaptureResult:
    path: str | None
    duration: float
    error: str | None
    automatic: bool
    discarded: bool


def _sounddevice():
    try:
        import sounddevice
        return sounddevice
    except (ImportError, OSError) as exc:
        raise CaptureError(f"Microphone support unavailable; install sounddevice and PortAudio: {exc}") from exc


def _devices(sd):
    try:
        devices = sd.query_devices()
        hosts = sd.query_hostapis()
        default = sd.default.device[0]
        return [(index, InputDevice(hosts[d['hostapi']]['name'], d['name'],
                                    d['max_input_channels'], int(round(d['default_samplerate'])),
                                    index == default))
                for index, d in enumerate(devices) if d['max_input_channels'] > 0]
    except Exception as exc:
        raise CaptureError(f"Cannot enumerate microphones; check audio devices: {exc}") from exc


def list_input_devices():
    """Return input devices, marking the system default, without opening a stream."""
    return [device for _, device in _devices(_sounddevice())]


def _peak(data):
    """Peak sample magnitude of 16-bit PCM bytes as 0.0-1.0."""
    if not data:
        return 0.0
    samples = array('h', data)
    if sys.byteorder != 'little':
        samples.byteswap()
    return min(1.0, max(abs(sample) for sample in samples) / 32768.0)


def _select(devices, identity):
    if identity is None:
        matches = [(i, d) for i, d in devices if d.is_default]
        label = 'system default input device'
    else:
        if not isinstance(identity, tuple) or len(identity) != 2:
            raise CaptureError('Device identity must be a (host_api, name) tuple.')
        matches = [(i, d) for i, d in devices if (d.host_api, d.name) == identity]
        label = repr(identity)
    if not matches:
        raise CaptureError(f"Microphone {label} not found; reconnect it or select another device.")
    if len(matches) != 1:
        raise CaptureError(f"Microphone {label} is ambiguous; select a uniquely named device.")
    return matches[0]


class MicrophoneCapture:
    """One-shot recorder. start() returns promptly; stop/discard wait for completion.

    identity=None selects the current system default, otherwise (host_api, name).
    callback receives a CaptureResult exactly once on the worker thread. Marshal
    it to the GUI thread. duration reports audio frames successfully written.
    """
    def __init__(self, identity=None, channels=None, callback=None, temp_dir=None):
        if channels not in (None, 1, 2):
            raise ValueError('channels must be None, 1 or 2')
        self.identity = identity
        self.channels = channels
        self.callback = callback
        self.temp_dir = temp_dir
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._discard = False
        self._frames = 0
        self._rate = 0
        self._level = 0.0
        self.result = None

    @property
    def duration(self):
        with self._lock:
            return self._frames / self._rate if self._rate else 0.0

    @property
    def level(self):
        """Peak sample magnitude of the most recent 100 ms block, 0.0-1.0."""
        with self._lock:
            return self._level

    def start(self):
        with self._lock:
            if self._thread is not None:
                raise CaptureError('Recorder can only be started once.')
            self._thread = threading.Thread(target=self._run, name='microphone-capture', daemon=True)
            self._thread.start()
        return self

    def request_stop(self):
        """Request stop without waiting; completion arrives via callback."""
        with self._lock:
            if self._thread is None:
                raise CaptureError('Recorder has not been started.')
            self._stop.set()

    def request_discard(self):
        """Request discard without waiting; completion arrives via callback."""
        with self._lock:
            if self._thread is None:
                raise CaptureError('Recorder has not been started.')
            if self.result is not None:
                raise CaptureError('Recording already completed; use discard() to delete it.')
            self._discard = True
            self._stop.set()

    def stop(self):
        """Stop and return the result; successful WAV belongs to the caller."""
        return self._finish(False)

    def discard(self):
        """Stop and delete the temporary WAV, including after automatic completion."""
        return self._finish(True)

    def _finish(self, discard):
        with self._lock:
            thread = self._thread
            if thread is None:
                raise CaptureError('Recorder has not been started.')
            if discard:
                self._discard = True
            self._stop.set()
        if thread is threading.current_thread():
            raise CaptureError('Do not call stop or discard from the completion callback.')
        thread.join()
        if discard and self.result.path:
            try:
                os.remove(self.result.path)
            except OSError as exc:
                raise CaptureError(f'Cannot delete temporary recording {self.result.path}: {exc}') from exc
            self.result = CaptureResult(None, self.result.duration, self.result.error,
                                        self.result.automatic, True)
        return self.result

    def _run(self):
        path = None
        error = None
        automatic = False
        try:
            sd = _sounddevice()
            index, device = _select(_devices(sd), self.identity)
            if device.sample_rate <= 0:
                raise CaptureError('Microphone has an invalid sample rate.')
            choices = (self.channels,) if self.channels else (1, 2)
            channels = None
            last_error = None
            for candidate in choices:
                if candidate > device.channels:
                    continue
                try:
                    sd.check_input_settings(device=index, channels=candidate, dtype='int16',
                                            samplerate=device.sample_rate)
                    channels = candidate
                    break
                except Exception as exc:
                    last_error = exc
            if channels is None:
                raise CaptureError(f'Microphone does not support requested 16-bit input settings: {last_error}')
            with self._lock:
                self._rate = device.sample_rate
            fd, path = tempfile.mkstemp(prefix='mic-', suffix='.wav', dir=self.temp_dir)
            os.close(fd)
            with wave.open(path, 'wb') as wav:
                wav.setnchannels(channels)
                wav.setsampwidth(2)
                wav.setframerate(device.sample_rate)
                with sd.RawInputStream(samplerate=device.sample_rate, channels=channels,
                                       dtype='int16', device=index) as stream:
                    limit = device.sample_rate * MAX_DURATION_SECONDS
                    block = max(1, device.sample_rate // 10)
                    while not self._stop.is_set() and self._frames < limit:
                        count = min(block, limit - self._frames)
                        data, overflowed = stream.read(count)
                        if overflowed:
                            raise CaptureError('Microphone input overflowed; close other audio applications and retry.')
                        data = bytes(data)
                        if len(data) != count * channels * 2:
                            raise CaptureError('Microphone returned incomplete audio; check the device and retry.')
                        wav.writeframesraw(data)
                        peak = _peak(data)
                        with self._lock:
                            self._frames += count
                            self._level = peak
                    automatic = self._frames >= limit
        except Exception as exc:
            error = f'Microphone recording failed; check the device and available disk space: {exc}'
        with self._lock:
            self._level = 0.0
            discarded = self._discard
            if path and (error or discarded):
                try:
                    os.remove(path)
                    path = None
                except OSError as exc:
                    error = f'{error or "Recording discarded"}; cannot delete temporary file {path}: {exc}'
            duration = self._frames / self._rate if self._rate else 0.0
            result = CaptureResult(path, duration, error, automatic, discarded)
            self.result = result
        if self.callback:
            try:
                self.callback(result)
            except Exception:
                pass  # GUI callback failures must not prevent recording cleanup.
