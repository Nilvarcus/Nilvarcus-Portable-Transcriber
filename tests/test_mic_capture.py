"""Hardware-free microphone capture tests; run with python tests/test_mic_capture.py."""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mic_capture as mic

real_sounddevice_loader = mic._sounddevice


class FakeSoundDevice:
    def __init__(self, overflow=False, pattern=b'\x01\x00'):
        self.default = type('Default', (), {'device': (0, -1)})()
        self.overflow = overflow
        self.pattern = pattern
        self.devices = [dict(name='Mic', hostapi=0, max_input_channels=2, default_samplerate=10)]
        self.opened = None

    def query_devices(self):
        return self.devices

    def query_hostapis(self):
        return [dict(name='API')]

    def check_input_settings(self, **kwargs):
        if getattr(self, 'reject_mono', False) and kwargs['channels'] == 1:
            raise ValueError('mono unavailable')

    def RawInputStream(self, **kwargs):
        self.opened = kwargs
        owner = self
        class Stream:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, count):
                return owner.pattern * count * kwargs['channels'], owner.overflow
        return Stream()


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.sd = FakeSoundDevice()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = patch.object(mic, '_sounddevice', return_value=self.sd)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_enumeration_and_selection_errors(self):
        d = mic.list_input_devices()[0]
        self.assertEqual((d.host_api, d.name, d.is_default), ('API', 'Mic', True))
        with self.assertRaisesRegex(mic.CaptureError, 'not found'):
            mic._select(mic._devices(self.sd), ('API', 'missing'))
        self.sd.devices.append(dict(self.sd.devices[0]))
        with self.assertRaisesRegex(mic.CaptureError, 'ambiguous'):
            mic._select(mic._devices(self.sd), ('API', 'Mic'))
        self.sd.default.device = (-1, -1)
        with self.assertRaisesRegex(mic.CaptureError, 'not found'):
            mic._select(mic._devices(self.sd), None)

    def test_automatic_stereo_wav_and_callback(self):
        done = threading.Event()
        results = []
        def callback(result):
            results.append(result)
            done.set()
        with patch.object(mic, 'MAX_DURATION_SECONDS', 1):
            capture = mic.MicrophoneCapture(('API', 'Mic'), 2, callback, self.temp.name).start()
            self.assertTrue(done.wait(3))
            result = capture.stop()
        self.assertEqual(results, [result])
        self.assertTrue(result.automatic)
        self.assertIsNone(result.error)
        self.assertEqual(result.duration, 1)
        self.assertEqual(capture.duration, 1)
        self.assertEqual(self.sd.opened['dtype'], 'int16')
        with wave.open(result.path, 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()), (2, 2, 10, 10))
        self.assertTrue(capture.discard().discarded)
        self.assertFalse(os.path.exists(result.path))

    def test_mono_fallback_to_stereo(self):
        self.sd.reject_mono = True
        done = threading.Event()
        with patch.object(mic, 'MAX_DURATION_SECONDS', 1):
            capture = mic.MicrophoneCapture(callback=lambda r: done.set(), temp_dir=self.temp.name).start()
            self.assertTrue(done.wait(3))
            result = capture.stop()
        self.assertIsNone(result.error)
        self.assertEqual(self.sd.opened['channels'], 2)

    def test_nonblocking_stop_and_discard(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        original = self.sd.RawInputStream
        def stream(**kwargs):
            obj = original(**kwargs)
            original_read = obj.read
            def read(count):
                entered.set()
                release.wait(3)
                return original_read(count)
            obj.read = read
            return obj
        self.sd.RawInputStream = stream
        capture = mic.MicrophoneCapture(callback=lambda r: done.set(), temp_dir=self.temp.name).start()
        self.assertTrue(entered.wait(3))
        capture.request_stop()
        capture.request_discard()
        self.assertFalse(done.is_set())
        release.set()
        self.assertTrue(done.wait(3))
        self.assertTrue(capture.result.discarded)
        self.assertIsNone(capture.result.path)

    def test_overflow_cleanup_and_callback_error(self):
        self.sd.overflow = True
        done = threading.Event()
        capture = mic.MicrophoneCapture(callback=lambda r: done.set(), temp_dir=self.temp.name).start()
        self.assertTrue(done.wait(3))
        result = capture.stop()
        self.assertIn('overflow', result.error)
        self.assertIsNone(result.path)
        self.assertEqual(os.listdir(self.temp.name), [])

    def test_device_and_disk_failures(self):
        self.sd.devices = []
        result = mic.MicrophoneCapture(temp_dir=self.temp.name).start().stop()
        self.assertIn('not found', result.error)
        self.sd.devices = [dict(name='Mic', hostapi=0, max_input_channels=1, default_samplerate=10)]
        with patch.object(mic.tempfile, 'mkstemp', side_effect=OSError('disk full')):
            result = mic.MicrophoneCapture(temp_dir=self.temp.name).start().stop()
        self.assertIn('disk full', result.error)

    def test_discard_and_one_shot(self):
        capture = mic.MicrophoneCapture(temp_dir=self.temp.name).start()
        result = capture.discard()
        self.assertTrue(result.discarded)
        self.assertIsNone(result.path)
        self.assertEqual(os.listdir(self.temp.name), [])
        with self.assertRaises(mic.CaptureError):
            capture.start()

    def test_level_tracks_peak_and_resets(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        self.sd.pattern = b'\x00\x40'  # 16384 = half full scale
        original = self.sd.RawInputStream
        def stream(**kwargs):
            obj = original(**kwargs)
            original_read = obj.read
            def read(count):
                entered.set()
                release.wait(3)
                return original_read(count)
            obj.read = read
            return obj
        self.sd.RawInputStream = stream
        capture = mic.MicrophoneCapture(callback=lambda r: done.set(), temp_dir=self.temp.name)
        self.assertEqual(capture.level, 0.0)
        capture.start()
        self.assertTrue(entered.wait(3))
        release.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and capture.level == 0.0:
            time.sleep(0.005)
        self.assertAlmostEqual(capture.level, 0.5, places=3)
        result = capture.stop()
        self.assertIsNone(result.error)
        self.assertEqual(capture.level, 0.0)
        self.assertTrue(done.is_set())

    def test_missing_dependency(self):
        with patch.dict(sys.modules, {'sounddevice': None}):
            with self.assertRaisesRegex(mic.CaptureError, 'install sounddevice'):
                real_sounddevice_loader()


if __name__ == '__main__':
    unittest.main()
