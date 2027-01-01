import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np

from orukeet_backend import OrukeetBackend, worker_main
from orukeet_native import install
from orukeet_native.backend import _Worker


class FakeWorker:
    fail_load = False
    fail_execution = False
    calls = []
    load_calls = []

    def __init__(self):
        self.device = None
        self.closed = False

    def request(self, op, **kwargs):
        if op == 'load':
            self.load_calls.append(kwargs.copy())
            self.device = kwargs['device']
            if self.device == 'cuda' and self.fail_load:
                raise RuntimeError('no GPU')
        if op == 'transcribe':
            self.calls.append((self.device, Path(kwargs['audio_path']).read_bytes()))
            if self.device == 'cuda' and self.fail_execution:
                raise RuntimeError('GPU execution failed')
            return {'segments': [{'start': -.1, 'end': 1.5, 'text': 'hello'}], 'coarse': True}
        return {}

    def close(self):
        self.closed = True


class BackendTests(unittest.TestCase):
    def setUp(self):
        FakeWorker.fail_load = FakeWorker.fail_execution = False
        FakeWorker.calls = []
        FakeWorker.load_calls = []

    def test_devices_load_f16(self):
        for device in ('cpu', 'cuda', 'auto'):
            with self.subTest(device=device), tempfile.TemporaryDirectory() as temp:
                model = Path(temp) / 'orukeet-v0.1.0-f16.gguf'
                with patch('orukeet_native.install.fetch', return_value=model) as fetch, \
                     patch('orukeet_native.install.resolve_device', return_value='cuda' if device == 'auto' else device), \
                     patch('orukeet_native.install.install_runtime', return_value=Path(temp)), \
                     patch('orukeet_native.backend._Worker', FakeWorker):
                    backend = OrukeetBackend(device=device, app_dir=temp)
                    try:
                        fetch.assert_called_once_with('f16', Path(temp), progress_callback=backend.status_callback)
                        self.assertEqual(FakeWorker.load_calls[-1]['model'], str(model.resolve()))
                    finally:
                        backend.close()

    def test_execution_fallback_timestamps_silence_and_progress(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'audio.wav'
            file.touch()
            FakeWorker.fail_execution = True
            with patch('orukeet_native.install.fetch', return_value=file) as fetch, \
                 patch('orukeet_native.install.resolve_device', return_value='cuda'), \
                 patch('orukeet_native.install.install_runtime', return_value=Path(temp)) as runtime, \
                 patch('orukeet_native.backend._Worker', FakeWorker), \
                 patch('orukeet_native.backend._duration', return_value=3), \
                 patch('orukeet_native.audio.windows', return_value=iter([
                     (0, np.ones(16000, dtype=np.float32)),
                     (1, np.zeros(16000, dtype=np.float32)),
                     (2, np.ones(16000, dtype=np.float32))])):
                progress, statuses = [], []
                backend = OrukeetBackend(app_dir=temp, status_callback=statuses.append)
                segments = backend.transcribe(file, lambda done, total: progress.append((done, total)))
                self.assertEqual(backend.device, 'cpu')
                self.assertEqual([(s['start'], s['end']) for s in segments], [(0, 1), (2, 3)])
                self.assertEqual(progress, [(1, 3), (2, 3), (3, 3)])
                self.assertEqual([c[0] for c in FakeWorker.calls], ['cuda', 'cpu', 'cpu'])
                self.assertEqual(FakeWorker.calls[0][1], FakeWorker.calls[1][1])
                self.assertTrue(any('coarse' in s for s in statuses))
                fetch.assert_called_once_with('f16', Path(temp), progress_callback=statuses.append)
                self.assertEqual([call['model'] for call in FakeWorker.load_calls], [str(file.resolve())] * 2)
                self.assertEqual([call.args[0] for call in runtime.call_args_list], ['cpu', 'cuda', 'cpu'])
                self.assertTrue(all(call.kwargs['progress_callback'] == statuses.append for call in runtime.call_args_list))
                backend.close()
                with self.assertRaises(RuntimeError):
                    backend.transcribe(file)

    def test_setup_failure_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch('orukeet_native.install.fetch', return_value=Path(temp)), \
             patch('orukeet_native.install.resolve_device', return_value='cuda'), \
             patch('orukeet_native.install.install_runtime', side_effect=OSError('network')) as runtime:
            with self.assertRaisesRegex(OSError, 'network'):
                OrukeetBackend(app_dir=temp)
            self.assertEqual(runtime.call_count, 1)

    def test_load_fallback(self):
        FakeWorker.fail_load = True
        with tempfile.TemporaryDirectory() as temp, \
             patch('orukeet_native.install.fetch', return_value=Path(temp)) as fetch, \
             patch('orukeet_native.install.resolve_device', return_value='cuda'), \
             patch('orukeet_native.install.install_runtime', return_value=Path(temp)), \
             patch('orukeet_native.backend._Worker', FakeWorker):
            backend = OrukeetBackend(app_dir=temp)
            self.assertEqual(backend.device, 'cpu')
            fetch.assert_called_once_with('f16', Path(temp), progress_callback=backend.status_callback)
            self.assertEqual([call['model'] for call in FakeWorker.load_calls], [str(Path(temp).resolve())] * 2)
            backend.close()

    def test_invalid_timestamps_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / 'audio.wav'
            audio.touch()
            with patch('orukeet_native.install.fetch', return_value=audio), \
                 patch('orukeet_native.install.resolve_device', return_value='cpu'), \
                 patch('orukeet_native.install.install_runtime', return_value=Path(temp)), \
                 patch('orukeet_native.backend._Worker', FakeWorker), \
                 patch('orukeet_native.audio.windows', return_value=iter([(0, np.ones(16000, dtype=np.float32))])):
                backend = OrukeetBackend(app_dir=temp)
                try:
                    with patch.object(backend._worker, 'request', return_value={'segments': [{'text': 'bad', 'start': float('nan'), 'end': 1}]}):
                        with self.assertRaisesRegex(ValueError, 'timestamps'):
                            backend.transcribe(audio)
                finally:
                    backend.close()

    def _repair_case(self, temp, chunks, results):
        audio = Path(temp) / 'audio.wav'
        audio.touch()
        statuses = []
        with patch('orukeet_native.install.fetch', return_value=audio), \
             patch('orukeet_native.install.resolve_device', return_value='cpu'), \
             patch('orukeet_native.install.install_runtime', return_value=Path(temp)), \
             patch('orukeet_native.backend._Worker', FakeWorker), \
             patch('orukeet_native.audio.windows', return_value=iter(chunks)):
            backend = OrukeetBackend(app_dir=temp, status_callback=statuses.append)
            try:
                with patch.object(backend._worker, 'request', side_effect=results):
                    segments = backend.transcribe(audio)
            finally:
                backend.close()
        return segments, statuses

    def test_overlapping_segment_trimmed(self):
        with tempfile.TemporaryDirectory() as temp:
            segments, statuses = self._repair_case(temp,
                [(0, np.ones(48000, dtype=np.float32))],
                [{'segments': [{'text': 'First.', 'start': 0.0, 'end': 1.5},
                               {'text': 'Second.', 'start': 1.4, 'end': 2.5}]}])
            self.assertEqual([(s['start'], s['end'], s['text']) for s in segments],
                             [(0.0, 1.5, 'First.'), (1.5, 2.5, 'Second.')])
            self.assertEqual([s for s in statuses if s.startswith('Adjusted')],
                             ['Adjusted 1 overlapping Orukeet segment timestamp(s)'])

    def test_swallowed_segment_merged(self):
        with tempfile.TemporaryDirectory() as temp:
            segments, statuses = self._repair_case(temp,
                [(0, np.ones(48000, dtype=np.float32))],
                [{'segments': [{'text': 'First.', 'start': 0.0, 'end': 2.0},
                               {'text': 'Second.', 'start': 1.0, 'end': 1.5}]}])
            self.assertEqual([(s['start'], s['end'], s['text']) for s in segments],
                             [(0.0, 2.0, 'First. Second.')])
            self.assertEqual([s for s in statuses if s.startswith('Adjusted')],
                             ['Adjusted 1 overlapping Orukeet segment timestamp(s)'])

    def test_cross_window_overlap_trimmed(self):
        with tempfile.TemporaryDirectory() as temp:
            segments, statuses = self._repair_case(temp,
                [(0, np.ones(48000, dtype=np.float32)),
                 (2.9999999999999996, np.ones(16000, dtype=np.float32))],
                [{'segments': [{'text': 'First.', 'start': 0.0, 'end': 3.0}]},
                 {'segments': [{'text': 'Second.', 'start': 0.0, 'end': 1.0}]}])
            self.assertEqual([s['text'] for s in segments], ['First.', 'Second.'])
            self.assertEqual(segments[0]['start'], 0.0)
            self.assertEqual(segments[0]['end'], 3.0)
            self.assertEqual(segments[1]['start'], 3.0)
            self.assertAlmostEqual(segments[1]['end'], 4.0)
            self.assertEqual([s for s in statuses if s.startswith('Adjusted')],
                             ['Adjusted 1 overlapping Orukeet segment timestamp(s)'])

    def test_unc_rejected(self):
        backend = OrukeetBackend.__new__(OrukeetBackend)
        with self.assertRaises(ValueError):
            backend.transcribe(r'\\server\share\audio.wav')

    def test_worker_auth_and_protocol(self):
        self.assertTrue(callable(worker_main))
        worker = _Worker()
        try:
            with self.assertRaisesRegex(RuntimeError, 'No model loaded'):
                worker.request('transcribe', audio_path='unused')
        finally:
            worker.close()

    def test_chunk_boundary_selects_lowest_energy(self):
        from orukeet_native.audio import split_point, SAMPLE_RATE
        samples = np.ones(30 * SAMPLE_RATE, dtype=np.float32)
        samples[25 * SAMPLE_RATE:25 * SAMPLE_RATE + 1600] = 0
        self.assertEqual(split_point(samples), 25 * SAMPLE_RATE + 1600)
        self.assertEqual(split_point(samples[:1234]), 1234)

    def test_sha256(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'x'
            file.write_bytes(b'abc')
            install.verify(file, hashlib.sha256(b'abc').hexdigest())
            with self.assertRaises(ValueError):
                install.verify(file, 'wrong')


if __name__ == '__main__':
    unittest.main()
