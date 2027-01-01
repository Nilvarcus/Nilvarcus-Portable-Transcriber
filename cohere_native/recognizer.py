"""Bindings to the pinned transcribe.cpp v0.6.0 C API, used only in a worker.

Every struct layout below was verified against transcribe_abi_struct_size()
of the pinned 0.6.0 Windows archives; the version and ABI-size guards refuse
to run against anything else because the 0.x ABI may break between minors.
"""
from __future__ import annotations

import array
import ctypes as c
import math
import os
import sys
from pathlib import Path

from orukeet_native.nvidia import segments_from_words as _group_words

RUNTIME_VERSION = '0.6.0'
LANGUAGE = 'en'
SAMPLE_RATE = 16000

# transcribe_abi_struct ids
_ABI_MODEL_LOAD_PARAMS = 0
_ABI_SESSION_PARAMS = 1
_ABI_RUN_PARAMS = 2
_ABI_SEGMENT = 6
_ABI_WORD = 7
_ABI_BACKEND_INIT_PARAMS = 15

# transcribe_backend_request
_BACKEND_CPU = 1
_BACKEND_CUDA = 5

# TRANSCRIBE_BACKEND_MASK_*
_MASK_CPU = 0x00000001
_MASK_CUDA = 0x00000008

# transcribe_timestamp_kind
_TIMESTAMPS_AUTO = 1
_TIMESTAMPS_SEGMENT = 2
_TIMESTAMPS_WORD = 3

# transcribe_task / style
_TASK_TRANSCRIBE = 0
_STYLE_VERBATIM = 1

# transcribe_status
_ERR_BACKEND = 8
_ERR_UNSUPPORTED_TIMESTAMPS = 12

# ggml-cuda.dll links the NVIDIA CUDA 12 runtime, which the transcribe.cpp
# release archives deliberately do not ship. The app vendors it as pinned
# NVIDIA wheels under <runtime dir>/../cuda-deps; those DLLs must be loaded
# before transcribe.dll so ggml-cuda.dll's imports resolve. Load order
# follows the cu12 provider: cudart, cublasLt, cublas.
_CUDA12_DLLS = ('cudart64_12.dll', 'cublasLt64_12.dll', 'cublas64_12.dll')


def _load_cuda_runtime(root):
    """Load the pinned CUDA 12 DLLs; returns (dll dir handles, libraries)."""
    deps = Path(root).parent / 'cuda-deps'
    missing = [name for name in _CUDA12_DLLS if not (deps / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f'Cohere CUDA 12 runtime missing at {deps}; run setup again so it is downloaded and verified')
    handles = []
    if sys.platform == 'win32':
        handles.append(os.add_dll_directory(str(deps)))
    libraries = [c.CDLL(str(deps / name)) for name in _CUDA12_DLLS]
    return handles, libraries


class BackendInitParams(c.Structure):
    _fields_ = [('struct_size', c.c_uint64), ('artifact_dir', c.c_char_p), ('allowed_backends', c.c_uint32)]


class ModelLoadParams(c.Structure):
    _fields_ = [('struct_size', c.c_uint64), ('backend', c.c_int), ('device', c.c_void_p),
                ('no_mmap', c.c_bool), ('metadata_only', c.c_bool)]


class SessionParams(c.Structure):
    _fields_ = [('struct_size', c.c_uint64), ('n_threads', c.c_int), ('kv_type', c.c_int), ('n_ctx', c.c_int32)]


class RunParams(c.Structure):
    _fields_ = [
        ('struct_size', c.c_uint64), ('task', c.c_int), ('timestamps', c.c_int),
        ('pnc', c.c_int), ('itn', c.c_int), ('diarize', c.c_int),
        ('language', c.c_char_p), ('target_language', c.c_char_p), ('keep_special_tags', c.c_bool),
        ('family', c.c_void_p), ('spec_k_drafts', c.c_int32),
        ('vocabulary', c.c_void_p), ('n_vocabulary', c.c_int32),
        ('prompt', c.c_char_p), ('prefix', c.c_char_p), ('transcript_style', c.c_int),
    ]


class Segment(c.Structure):
    _fields_ = [('struct_size', c.c_uint64), ('t0_ms', c.c_int64), ('t1_ms', c.c_int64),
                ('first_word', c.c_int), ('n_words', c.c_int), ('first_token', c.c_int),
                ('n_tokens', c.c_int), ('text', c.c_char_p), ('speaker_id', c.c_int32)]


class Word(c.Structure):
    _fields_ = [('struct_size', c.c_uint64), ('t0_ms', c.c_int64), ('t1_ms', c.c_int64),
                ('seg_index', c.c_int), ('first_token', c.c_int), ('n_tokens', c.c_int),
                ('text', c.c_char_p)]


class CohereRecognizer:
    """One loaded model + session; not thread-safe (the worker owns it)."""

    def __init__(self, runtime: str, model_path: str, device: str):
        if device not in ('cpu', 'cuda'):
            raise ValueError(f'Invalid Cohere recognizer device: {device}')
        self.device = device
        root = Path(runtime).resolve()
        self._dll_dir = None
        self._cuda_dirs = []
        self._cuda_libs = []
        if device == 'cuda':
            self._cuda_dirs, self._cuda_libs = _load_cuda_runtime(root)
        if sys.platform == 'win32':
            self._dll_dir = os.add_dll_directory(str(root))
            library = root / 'transcribe.dll'
        else:
            library = root / ('libtranscribe.dylib' if sys.platform == 'darwin' else 'libtranscribe.so')
        if not library.is_file():
            raise FileNotFoundError(f'transcribe library missing: {library}')
        # ggml loads backend modules from the library directory.
        os.environ['GGML_BACKEND_DL_PATH'] = str(library.parent)
        self.lib = c.CDLL(str(library))
        self._bind()
        version = self.lib.transcribe_version().decode('utf-8', 'replace')
        if version != RUNTIME_VERSION:
            raise RuntimeError(f'transcribe.cpp {RUNTIME_VERSION} required, runtime reports {version}')
        self._check_abi()
        params = BackendInitParams()
        self.lib.transcribe_backend_init_params_init(c.byref(params))
        params.artifact_dir = str(library.parent).encode('utf-8')
        # The CPU lane bundles a Vulkan module; keep it masked out so backend
        # choice stays explicit and predictable (Orukeet parity).
        params.allowed_backends = _MASK_CPU if device == 'cpu' else _MASK_CPU | _MASK_CUDA
        status = self.lib.transcribe_init_backends_ex(c.byref(params))
        if status:
            raise RuntimeError(self._error('backend init failed', status))
        # A module whose system dependencies are missing is skipped quietly, so
        # an explicit CUDA request has to probe the registry to fail loudly.
        if device == 'cuda' and not self.lib.transcribe_backend_available(_BACKEND_CUDA):
            raise RuntimeError('CUDA backend did not load (NVIDIA driver may not support CUDA 12); '
                               'choose CPU or update the driver')
        load = ModelLoadParams()
        self.lib.transcribe_model_load_params_init(c.byref(load))
        load.backend = _BACKEND_CPU if device == 'cpu' else _BACKEND_CUDA
        self.model = c.c_void_p()
        status = self.lib.transcribe_model_load_file(
            str(model_path).encode('utf-8'), c.byref(load), c.byref(self.model))
        if status:
            self.model = None
            raise RuntimeError(self._error('model load failed', status))
        self.session = c.c_void_p()
        status = self.lib.transcribe_session_init(self.model, None, c.byref(self.session))
        if status:
            self.model_free()
            self.session = None
            raise RuntimeError(self._error('session init failed', status))

    def _bind(self):
        specs = {
            'version': ([], c.c_char_p),
            'version_commit': ([], c.c_char_p),
            'status_string': ([c.c_int], c.c_char_p),
            'abi_struct_size': ([c.c_int], c.c_size_t),
            'backend_init_params_init': ([c.POINTER(BackendInitParams)], None),
            'init_backends_ex': ([c.POINTER(BackendInitParams)], c.c_int),
            'backend_available': ([c.c_int], c.c_bool),
            'model_load_params_init': ([c.POINTER(ModelLoadParams)], None),
            'model_load_file': ([c.c_char_p, c.POINTER(ModelLoadParams), c.POINTER(c.c_void_p)], c.c_int),
            'model_free': ([c.c_void_p], None),
            'session_init': ([c.c_void_p, c.POINTER(SessionParams), c.POINTER(c.c_void_p)], c.c_int),
            'session_free': ([c.c_void_p], None),
            'run_params_init': ([c.POINTER(RunParams)], None),
            'run': ([c.c_void_p, c.POINTER(c.c_float), c.c_int, c.POINTER(RunParams)], c.c_int),
            'n_segments': ([c.c_void_p], c.c_int),
            'n_words': ([c.c_void_p], c.c_int),
            'segment_init': ([c.POINTER(Segment)], None),
            'get_segment': ([c.c_void_p, c.c_int, c.POINTER(Segment)], c.c_int),
            'word_init': ([c.POINTER(Word)], None),
            'get_word': ([c.c_void_p, c.c_int, c.POINTER(Word)], c.c_int),
            'full_text': ([c.c_void_p], c.c_char_p),
            'returned_timestamp_kind': ([c.c_void_p], c.c_int),
        }
        for name, (args, result) in specs.items():
            fn = getattr(self.lib, 'transcribe_' + name)
            fn.argtypes, fn.restype = args, result

    def _check_abi(self):
        expected = [
            (_ABI_MODEL_LOAD_PARAMS, ModelLoadParams), (_ABI_SESSION_PARAMS, SessionParams),
            (_ABI_RUN_PARAMS, RunParams), (_ABI_SEGMENT, Segment), (_ABI_WORD, Word),
            (_ABI_BACKEND_INIT_PARAMS, BackendInitParams),
        ]
        for which, struct in expected:
            size = self.lib.transcribe_abi_struct_size(which)
            if not size:
                raise RuntimeError(f'transcribe.cpp cannot verify ABI struct {which}')
            if size != c.sizeof(struct):
                raise RuntimeError(f'transcribe.cpp ABI struct {which} size {size} != binding size {c.sizeof(struct)}')

    def _error(self, action, status):
        detail = self.lib.transcribe_status_string(status)
        detail = detail.decode('utf-8', 'replace') if detail else f'status {status}'
        return f'transcribe.cpp {action}: {detail} ({status})'

    def model_free(self):
        if getattr(self, 'model', None):
            self.lib.transcribe_model_free(self.model)
            self.model = None

    def close(self):
        if getattr(self, 'session', None):
            self.lib.transcribe_session_free(self.session)
            self.session = None
        self.model_free()

    def _run(self, buf, count, timestamps, language):
        params = RunParams()
        self.lib.transcribe_run_params_init(c.byref(params))
        params.task = _TASK_TRANSCRIBE
        params.timestamps = timestamps
        params.language = language.encode('utf-8') if language and language != 'auto' else None
        params.transcript_style = _STYLE_VERBATIM
        return self.lib.transcribe_run(self.session, buf, count, c.byref(params))

    def _rows(self):
        """Copy session-owned rows out immediately after the run."""
        segments = []
        for i in range(self.lib.transcribe_n_segments(self.session)):
            row = Segment()
            self.lib.transcribe_segment_init(c.byref(row))
            if self.lib.transcribe_get_segment(self.session, i, c.byref(row)) or row.text is None:
                continue
            segments.append(dict(text=row.text.decode('utf-8', 'replace'),
                                 start=row.t0_ms / 1000.0, end=row.t1_ms / 1000.0))
        words = []
        for i in range(self.lib.transcribe_n_words(self.session)):
            row = Word()
            self.lib.transcribe_word_init(c.byref(row))
            if self.lib.transcribe_get_word(self.session, i, c.byref(row)) or row.text is None:
                continue
            # Word rows may carry surrounding spacing; normalise so the
            # sentence regroup below can join with single spaces.
            words.append(dict(text=row.text.decode('utf-8', 'replace').strip(),
                              start=row.t0_ms / 1000.0, end=row.t1_ms / 1000.0))
        return segments, words

    def transcribe(self, samples: array.array, language: str | None = LANGUAGE):
        duration = len(samples) / SAMPLE_RATE
        if not duration:
            return dict(segments=[], coarse=False)
        buf = (c.c_float * len(samples)).from_buffer(samples)
        # Ask for words; settle for segments, then the library's AUTO, when
        # the family refuses a finer granularity.
        status = self._run(buf, len(samples), _TIMESTAMPS_WORD, language)
        if status == _ERR_UNSUPPORTED_TIMESTAMPS:
            status = self._run(buf, len(samples), _TIMESTAMPS_SEGMENT, language)
        if status == _ERR_UNSUPPORTED_TIMESTAMPS:
            status = self._run(buf, len(samples), _TIMESTAMPS_AUTO, language)
        if status:
            raise RuntimeError(self._error('run failed', status))
        segments, words = self._rows()
        full = (self.lib.transcribe_full_text(self.session) or b'').decode('utf-8', 'replace')
        # cohere_v2 emits one segment row per chunk but per-word timings,
        # so word grouping produces the usable sentence cues (Orukeet parity).
        if words:
            rows, coarse = segments_from_words(words, duration), False
        elif segments:
            spans_chunk = all(row['start'] <= 0.01 and row['end'] >= duration - 0.01
                              for row in segments)
            rows, coarse = segments, spans_chunk
        elif full.strip():
            rows, coarse = [dict(text=full.strip(), start=0.0, end=duration)], True
        else:
            rows, coarse = [], False
        for row in rows:
            if (not math.isfinite(row['start']) or not math.isfinite(row['end'])
                    or row['end'] < row['start'] or row['start'] < 0.0):
                raise ValueError('Cohere returned invalid segment timestamps')
        return dict(segments=rows, coarse=coarse)


def segments_from_words(words, duration):
    """Group word rows into sentence-ish segments (shared with the Orukeet lane)."""
    return _group_words(dict(words=words, text=''), duration)
