"""Cohere backend behaviour with a fake worker: windowing, timestamps, fallback.

No inference, downloads, or native libraries are used (mirrors test_orukeet_native).
"""
import ctypes
import hashlib
import sys
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np

from cohere_backend import CohereBackend, worker_main
from cohere_native import install
from cohere_native.backend import _Worker
from cohere_native import recognizer
from cohere_native.recognizer import (
    BackendInitParams,
    ModelLoadParams,
    RunParams,
    Segment,
    SessionParams,
    Word,
    segments_from_words,
)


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

    def test_devices_load_q8(self):
        for device in ('cpu', 'cuda', 'auto'):
            with self.subTest(device=device), tempfile.TemporaryDirectory() as temp:
                model = Path(temp) / 'cohere-transcribe-2.0-nano-Q8_0.gguf'
                with patch('cohere_native.install.fetch', return_value=model) as fetch, \
                     patch('cohere_native.install.resolve_device', return_value='cuda' if device == 'auto' else device), \
                     patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
                     patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)) as deps, \
                     patch('cohere_native.backend._Worker', FakeWorker):
                    backend = CohereBackend(device=device, app_dir=temp)
                    try:
                        fetch.assert_called_once_with('q8', Path(temp), progress_callback=backend.status_callback)
                        self.assertEqual(FakeWorker.load_calls[-1]['model'], str(model.resolve()))
                        # The CUDA 12 runtime is only needed off the CPU lane.
                        self.assertEqual(deps.called, device != 'cpu')
                    finally:
                        backend.close()

    def test_execution_fallback_timestamps_silence_and_progress(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'audio.wav'
            file.touch()
            FakeWorker.fail_execution = True
            with patch('cohere_native.install.fetch', return_value=file) as fetch, \
                 patch('cohere_native.install.resolve_device', return_value='cuda'), \
                 patch('cohere_native.install.install_runtime', return_value=Path(temp)) as runtime, \
                 patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)) as deps, \
                 patch('cohere_native.backend._Worker', FakeWorker), \
                 patch('cohere_native.backend._duration', return_value=3), \
                 patch('orukeet_native.audio.windows', return_value=iter([
                     (0, np.ones(16000, dtype=np.float32)),
                     (1, np.zeros(16000, dtype=np.float32)),
                     (2, np.ones(16000, dtype=np.float32))])):
                progress, statuses = [], []
                backend = CohereBackend(app_dir=temp, status_callback=statuses.append)
                segments = backend.transcribe(file, lambda done, total: progress.append((done, total)))
                self.assertEqual(backend.device, 'cpu')
                # Window 1 (silent) is skipped; the negative start clamps to the window offset.
                self.assertEqual([(s['start'], s['end']) for s in segments], [(0, 1), (2, 3)])
                self.assertEqual(progress, [(1, 3), (2, 3), (3, 3)])
                self.assertEqual([c[0] for c in FakeWorker.calls], ['cuda', 'cpu', 'cpu'])
                self.assertEqual(FakeWorker.calls[0][1], FakeWorker.calls[1][1])
                self.assertTrue(any('coarse' in s for s in statuses))
                fetch.assert_called_once_with('q8', Path(temp), progress_callback=statuses.append)
                self.assertEqual([call['model'] for call in FakeWorker.load_calls], [str(file.resolve())] * 2)
                self.assertEqual([call.args[0] for call in runtime.call_args_list], ['cpu', 'cuda', 'cpu'])
                self.assertEqual(deps.call_count, 1)
                self.assertTrue(all(call.kwargs['progress_callback'] == statuses.append for call in runtime.call_args_list))
                backend.close()
                with self.assertRaises(RuntimeError):
                    backend.transcribe(file)

    def test_setup_failure_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch('cohere_native.install.fetch', return_value=Path(temp)), \
             patch('cohere_native.install.resolve_device', return_value='cuda'), \
             patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)) as deps, \
             patch('cohere_native.install.install_runtime', side_effect=OSError('network')) as runtime:
            with self.assertRaisesRegex(OSError, 'network'):
                CohereBackend(app_dir=temp)
            self.assertEqual(runtime.call_count, 1)
            deps.assert_not_called()

    def test_cuda_deps_install_order_and_setup_failure(self):
        order = []

        class OrderWorker(FakeWorker):
            def request(self, op, **kwargs):
                order.append(op)
                return super().request(op, **kwargs)

        with tempfile.TemporaryDirectory() as temp, \
             patch('cohere_native.install.fetch', return_value=Path(temp)), \
             patch('cohere_native.install.resolve_device', return_value='cuda'), \
             patch('cohere_native.install.install_runtime',
                   side_effect=lambda device, *a, **k: order.append('runtime:' + device) or Path(temp)), \
             patch('cohere_native.install.install_cuda_deps',
                   side_effect=lambda *a, **k: order.append('deps') or Path(temp)), \
             patch('cohere_native.backend._Worker', OrderWorker):
            backend = CohereBackend(app_dir=temp)
            backend.close()
        # deps land after the CUDA archive and before the worker is started.
        self.assertEqual(order, ['runtime:cpu', 'runtime:cuda', 'deps', 'load'])

        with tempfile.TemporaryDirectory() as temp, \
             patch('cohere_native.install.fetch', return_value=Path(temp)), \
             patch('cohere_native.install.resolve_device', return_value='cuda'), \
             patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
             patch('cohere_native.install.install_cuda_deps', side_effect=ValueError('SHA-256 mismatch: cudart')) as deps, \
             patch('cohere_native.backend._Worker', FakeWorker):
            FakeWorker.load_calls = []
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                CohereBackend(app_dir=temp)
            self.assertEqual(deps.call_count, 1)
            self.assertEqual(FakeWorker.load_calls, [])

    def test_load_fallback(self):
        FakeWorker.fail_load = True
        with tempfile.TemporaryDirectory() as temp, \
             patch('cohere_native.install.fetch', return_value=Path(temp)) as fetch, \
             patch('cohere_native.install.resolve_device', return_value='cuda'), \
             patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
             patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)), \
             patch('cohere_native.backend._Worker', FakeWorker):
            backend = CohereBackend(app_dir=temp)
            self.assertEqual(backend.device, 'cpu')
            fetch.assert_called_once_with('q8', Path(temp), progress_callback=backend.status_callback)
            self.assertEqual([call['model'] for call in FakeWorker.load_calls], [str(Path(temp).resolve())] * 2)
            backend.close()

    def test_explicit_device_errors_surface(self):
        FakeWorker.fail_load = True
        with tempfile.TemporaryDirectory() as temp, \
             patch('cohere_native.install.fetch', return_value=Path(temp)), \
             patch('cohere_native.install.resolve_device', return_value='cuda'), \
             patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
             patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)), \
             patch('cohere_native.backend._Worker', FakeWorker):
            with self.assertRaisesRegex(RuntimeError, 'no GPU'):
                CohereBackend(device='cuda', app_dir=temp)

    def test_invalid_timestamps_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / 'audio.wav'
            audio.touch()
            with patch('cohere_native.install.fetch', return_value=audio), \
                 patch('cohere_native.install.resolve_device', return_value='cpu'), \
                 patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
                 patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)), \
                 patch('cohere_native.backend._Worker', FakeWorker), \
                 patch('orukeet_native.audio.windows', return_value=iter([(0, np.ones(16000, dtype=np.float32))])):
                backend = CohereBackend(app_dir=temp)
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
        with patch('cohere_native.install.fetch', return_value=audio), \
             patch('cohere_native.install.resolve_device', return_value='cpu'), \
             patch('cohere_native.install.install_runtime', return_value=Path(temp)), \
             patch('cohere_native.install.install_cuda_deps', return_value=Path(temp)), \
             patch('cohere_native.backend._Worker', FakeWorker), \
             patch('orukeet_native.audio.windows', return_value=iter(chunks)):
            backend = CohereBackend(app_dir=temp, status_callback=statuses.append)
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
                             ['Adjusted 1 overlapping Cohere segment timestamp(s)'])

    def test_swallowed_segment_merged(self):
        with tempfile.TemporaryDirectory() as temp:
            segments, statuses = self._repair_case(temp,
                [(0, np.ones(48000, dtype=np.float32))],
                [{'segments': [{'text': 'First.', 'start': 0.0, 'end': 2.0},
                               {'text': 'Second.', 'start': 1.0, 'end': 1.5}]}])
            self.assertEqual([(s['start'], s['end'], s['text']) for s in segments],
                             [(0.0, 2.0, 'First. Second.')])
            self.assertEqual([s for s in statuses if s.startswith('Adjusted')],
                             ['Adjusted 1 overlapping Cohere segment timestamp(s)'])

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
                             ['Adjusted 1 overlapping Cohere segment timestamp(s)'])

    def test_invalid_device_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Invalid Cohere device'):
            CohereBackend(device='metal')

    def test_unc_rejected(self):
        backend = CohereBackend.__new__(CohereBackend)
        with self.assertRaises(ValueError):
            backend.transcribe(r'\\server\share\audio.wav')

    def test_worker_auth_and_protocol(self):
        self.assertTrue(callable(worker_main))
        # The frozen re-exec hook exists for the cohere worker flag.
        source = (Path(__file__).resolve().parent.parent / 'transcribe_gui.pyw').read_text(encoding='utf-8')
        self.assertIn('--cohere-worker', source)
        worker = _Worker()
        try:
            self.assertEqual(_Worker.reexec_flag, '--cohere-worker')
            self.assertEqual(_Worker.module, 'cohere_native.worker')
            with self.assertRaisesRegex(RuntimeError, 'No model loaded'):
                worker.request('transcribe', audio_path='unused')
        finally:
            worker.close()

    def test_segments_from_words(self):
        words = [dict(text='Hello', start=0.0, end=0.3), dict(text='world.', start=0.3, end=0.7),
                 dict(text='Second', start=1.0, end=1.2), dict(text='one!', start=1.2, end=1.5)]
        self.assertEqual(segments_from_words(words, 2.0), [
            dict(text='Hello world.', start=0.0, end=0.7),
            dict(text='Second one!', start=1.0, end=1.5),
        ])
        # No punctuation: cap at 24 words per segment.
        long = [dict(text=f'w{i}', start=i * .1, end=i * .1 + .05) for i in range(30)]
        rows = segments_from_words(long, 3.0)
        self.assertEqual([len(r['text'].split()) for r in rows], [24, 6])
        self.assertEqual(rows[0]['start'], 0.0)
        self.assertEqual(rows[-1]['end'], 2.95)
        self.assertEqual(segments_from_words([], 1.0), [])

    def test_sha256(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'x'
            file.write_bytes(b'abc')
            install.verify(file, hashlib.sha256(b'abc').hexdigest())
            with self.assertRaises(ValueError):
                install.verify(file, 'wrong')


_ABI_STRUCTS = {0: ModelLoadParams, 1: SessionParams, 2: RunParams, 6: Segment, 7: Word, 15: BackendInitParams}


class StubLibrary:
    """Stand-in for transcribe.dll built from the binding's own structs."""

    def __init__(self, words=(), segments=(), text='', statuses=(0,), cuda_available=True, version=b'0.6.0'):
        self.words = list(words)
        self.segments = list(segments)
        self.text = text
        self.statuses = list(statuses)
        self.cuda_available = cuda_available
        self.version = version
        self.runs = []

    def __getattr__(self, name):
        def call(*args):
            return self._dispatch(name, args)
        return call

    def _dispatch(self, name, args):
        if name == 'transcribe_version':
            return self.version
        if name == 'transcribe_version_commit':
            return b'0' * 40
        if name == 'transcribe_status_string':
            return b'status text'
        if name == 'transcribe_abi_struct_size':
            return ctypes.sizeof(_ABI_STRUCTS[args[0]])
        if name == 'transcribe_backend_available':
            return self.cuda_available
        if name == 'transcribe_n_words':
            return len(self.words)
        if name == 'transcribe_n_segments':
            return len(self.segments)
        if name in ('transcribe_get_word', 'transcribe_get_segment'):
            row = (self.words if name.endswith('word') else self.segments)[args[1]]
            target = args[2]._obj
            target.t0_ms, target.t1_ms = row['t0_ms'], row['t1_ms']
            target.text = row['text'].encode()
            return 0
        if name == 'transcribe_run':
            self.runs.append(args[3]._obj.timestamps)
            return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if name == 'transcribe_full_text':
            return self.text.encode()
        if name == 'transcribe_returned_timestamp_kind':
            return 3
        return 0


def _runtime(temp, device, deps=True):
    runtime = Path(temp) / '.tools' / 'runtimes' / 'cohere' / device
    runtime.mkdir(parents=True)
    (runtime / 'transcribe.dll').write_bytes(b'dll')
    if deps:
        folder = runtime.parent / 'cuda-deps'
        folder.mkdir()
        for name in ('cudart64_12.dll', 'cublasLt64_12.dll', 'cublas64_12.dll'):
            (folder / name).write_bytes(name.encode())
    return runtime


class RecognizerTests(unittest.TestCase):
    def _recognizer(self, temp, stub, device='cpu', deps=True):
        runtime = _runtime(temp, device, deps)
        model = Path(temp) / 'model.gguf'
        model.write_bytes(b'model')
        with patch.object(recognizer.c, 'CDLL', side_effect=lambda path: stub):
            return recognizer.CohereRecognizer(runtime, model, device)

    def test_word_rows_group_into_cues(self):
        words = [dict(t0_ms=0, t1_ms=300, text=' Hello'), dict(t0_ms=300, t1_ms=700, text=' world.'),
                 dict(t0_ms=1000, t1_ms=1200, text=' Second'), dict(t0_ms=1200, t1_ms=1500, text=' one!')]
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, StubLibrary(words=words))
            try:
                result = rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()
        self.assertFalse(result['coarse'])
        self.assertEqual([(s['text'], s['start'], s['end']) for s in result['segments']],
                         [('Hello world.', 0.0, 0.7), ('Second one!', 1.0, 1.5)])

    def test_chunk_spanning_segment_is_coarse(self):
        stub = StubLibrary(segments=[dict(t0_ms=0, t1_ms=1000, text='All of it.')])
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, stub)
            try:
                result = rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()
        self.assertTrue(result['coarse'])
        self.assertEqual(result['segments'], [dict(text='All of it.', start=0.0, end=1.0)])

    def test_text_only_result_is_coarse(self):
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, StubLibrary(text='Just words.'))
            try:
                result = rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()
        self.assertTrue(result['coarse'])
        self.assertEqual(result['segments'], [dict(text='Just words.', start=0.0, end=1.0)])

    def test_empty_result_has_no_cues(self):
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, StubLibrary())
            try:
                result = rec.transcribe(array('f', [0.1] * 16000))
                empty = rec.transcribe(array('f'))
            finally:
                rec.close()
        self.assertEqual(result, dict(segments=[], coarse=False))
        self.assertEqual(empty, dict(segments=[], coarse=False))

    def test_unsupported_timestamps_retry(self):
        words = [dict(t0_ms=0, t1_ms=700, text='Hello world.')]
        stub = StubLibrary(words=words, statuses=(12, 0))
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, stub)
            try:
                result = rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()
        self.assertEqual(stub.runs, [3, 2])
        self.assertEqual(result['segments'], [dict(text='Hello world.', start=0.0, end=0.7)])

        stub = StubLibrary(statuses=(12, 12, 12))
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, stub)
            try:
                with self.assertRaisesRegex(RuntimeError, 'run failed'):
                    rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()
        self.assertEqual(stub.runs, [3, 2, 1])

    def test_run_error_raises(self):
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, StubLibrary(statuses=(8,)))
            try:
                with self.assertRaisesRegex(RuntimeError, 'run failed'):
                    rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()

    def test_invalid_word_timestamps(self):
        words = [dict(t0_ms=500, t1_ms=100, text='Backwards.')]
        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer(temp, StubLibrary(words=words))
            try:
                with self.assertRaisesRegex(ValueError, 'invalid segment timestamps'):
                    rec.transcribe(array('f', [0.1] * 16000))
            finally:
                rec.close()

    def test_cuda_missing_deps_fails_before_any_load(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = _runtime(temp, 'cuda', deps=False)
            model = Path(temp) / 'model.gguf'
            model.write_bytes(b'model')
            with patch.object(recognizer.c, 'CDLL') as cdll:
                with self.assertRaisesRegex(FileNotFoundError, 'CUDA 12 runtime missing at'):
                    recognizer.CohereRecognizer(runtime, model, 'cuda')
                cdll.assert_not_called()

    def test_cuda_loads_runtime_before_transcribe(self):
        calls = []
        stub = StubLibrary()

        def loader(path):
            calls.append(Path(path).name)
            return stub

        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer_with_loader(temp, loader)
            rec.close()
        self.assertEqual(calls, ['cudart64_12.dll', 'cublasLt64_12.dll', 'cublas64_12.dll',
                                 'transcribe.dll'])

    def _recognizer_with_loader(self, temp, loader, device='cuda'):
        runtime = _runtime(temp, device)
        model = Path(temp) / 'model.gguf'
        model.write_bytes(b'model')
        with patch.object(recognizer.c, 'CDLL', side_effect=loader):
            return recognizer.CohereRecognizer(runtime, model, device)

    def test_cuda_backend_not_registered_says_why(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(RuntimeError, 'CUDA backend did not load'):
                self._recognizer(temp, StubLibrary(cuda_available=False), device='cuda')

    def test_cpu_lane_ignores_cuda_deps(self):
        calls = []

        def loader(path):
            calls.append(Path(path).name)
            return StubLibrary()

        with tempfile.TemporaryDirectory() as temp:
            rec = self._recognizer_with_loader(temp, loader, device='cpu')
            rec.close()
        self.assertEqual(calls, ['transcribe.dll'])


if __name__ == '__main__':
    unittest.main()
