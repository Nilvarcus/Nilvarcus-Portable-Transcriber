"""Pinned, app-local Cohere Nano setup; inference never downloads anything.

Mirrors orukeet_native.install and reuses its download/extraction primitives;
assets land under .tools/models/cohere and .tools/runtimes/cohere.
"""
import hashlib
import json
import os
import platform
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile

from orukeet_native.install import (
    _download,
    _extract,
    _safe_name,
    _setup_lock,
    file_digest,
    verify,
)

MODEL_ARTIFACT = 'q8'
RUNTIME_VERSION = '0.6.0'
LOCK_NAME = 'cohere-setup.lock'
CUDA_DEPS = 'cuda-deps'

# ggml-cuda.dll links the CUDA 12 runtime that the transcribe.cpp archive does
# not ship: the pinned NVIDIA wheels below provide exactly these three DLLs.
# Load order follows the cu12 provider: cudart, cublasLt, cublas.
CUDA_DEPS_DLLS = ('cudart64_12.dll', 'cublasLt64_12.dll', 'cublas64_12.dll')

# SHA-256 of canonical per-file hash maps derived from the verified v0.6.0
# Windows x64 archives. This anchors the receipt, not just the archive download.
_WINDOWS_FILE_MAPS = {
    'd30604227513b5b6545544940806379b5d4e2349efd47265d4db6611cdab453f':
        'c2a5647d6c93c52e7c40a68c32515b8b5a2c6f3dd7efbe9e362db8d4be32770f',
    '6478edc9fba3c0be3b7c8b53a657624175b61a10acbc3680ec4507f70f855246':
        '73fff74f36dd3c2a463a7783c652575a008cea62283e21437d117d4a5ac09ab5',
}


def resolve_device(device):
    if device not in ('auto', 'cpu', 'cuda'):
        raise ValueError(f'Invalid Cohere device: {device}')
    if device != 'auto':
        return device
    if shutil.which('nvidia-smi'):
        try:
            if subprocess.run(['nvidia-smi', '-L'], capture_output=True, timeout=5).returncode == 0:
                return 'cuda'
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 'cpu'


def _catalog():
    return json.loads(Path(__file__).with_name('native_runtimes.json').read_text(encoding='utf-8'))


def _platform_tag():
    arch = platform.machine().lower()
    arch = 'arm64' if arch in ('arm64', 'aarch64') else 'x86_64' if arch in ('amd64', 'x86_64') else arch
    tag = ('win_amd64' if sys.platform == 'win32' and arch == 'x86_64' else 'unsupported')
    return tag, arch


def runtime_spec(device):
    if device not in ('cpu', 'cuda'):
        raise ValueError(f'No Cohere runtime for device: {device}')
    tag, arch = _platform_tag()
    try:
        return _catalog()[device]['platforms'][tag]
    except KeyError:
        raise ValueError(f'No pinned {device} Cohere runtime for {sys.platform}/{arch}') from None


def cuda_deps_spec():
    """Pinned NVIDIA wheels that supply the CUDA 12 runtime for ggml-cuda.dll."""
    tag, arch = _platform_tag()
    try:
        return _catalog()[CUDA_DEPS]['platforms'][tag]
    except KeyError:
        raise ValueError(f'No pinned Cohere CUDA runtime for {sys.platform}/{arch}') from None


def _check_runtime(destination, digest, spec):
    destination = Path(destination)
    receipt = json.loads((destination / 'receipt.json').read_text(encoding='utf-8'))
    files = receipt.get('files')
    if receipt.get('spec_sha256') != digest or not isinstance(files, dict) or not files:
        raise ValueError('Invalid Cohere runtime receipt')
    archives = spec.get('archives', [])
    expected = _WINDOWS_FILE_MAPS.get(archives[0]['sha256']) if len(archives) == 1 else None
    if expected:
        actual = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if actual != expected:
            raise ValueError('Cohere runtime receipt does not match pinned SDK files')
        actual_files = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file()}
        if actual_files != set(files) | {'receipt.json'}:
            raise ValueError('Unexpected or missing Cohere runtime files')
    for name, sha in files.items():
        path = _safe_name(name)
        target = destination.joinpath(*path.parts)
        if not target.resolve().is_relative_to(destination.resolve()) or target.is_symlink():
            raise ValueError('Unsafe Cohere runtime receipt path')
        verify(target, sha)


def install_runtime(device, app_dir, progress_callback=None):
    spec = runtime_spec(device)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    root = Path(app_dir) / '.tools' / 'runtimes' / 'cohere'
    destination = root / device
    with _setup_lock(app_dir, LOCK_NAME):
        if destination.exists():
            _check_runtime(destination, digest, spec)
            return destination
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.install-', dir=root) as temp:
            temp = Path(temp)
            staging = temp / 'runtime'
            staging.mkdir()
            for index, item in enumerate(spec['archives']):
                archive = temp / ('archive-' + str(index))
                _download(item['url'], archive, item['size_bytes'], item['sha256'], progress_callback)
                _extract(archive, staging)
            children = list(staging.iterdir())
            if len(children) == 1 and children[0].is_dir() and children[0].name not in ('lib', 'bin'):
                staging = children[0]
            files = {}
            for path in staging.rglob('*'):
                if path.is_file():
                    with path.open('rb') as stream:
                        files[path.relative_to(staging).as_posix()] = file_digest(stream).hexdigest()
            if not any(Path(name).name == 'transcribe.dll' for name in files):
                raise ValueError('Cohere runtime archive lacks the transcribe.cpp library')
            if 'receipt.json' in files:
                raise ValueError('Cohere runtime archive contains reserved receipt')
            (staging / 'receipt.json').write_text(
                json.dumps({'spec_sha256': digest, 'files': files}, indent=2), encoding='utf-8')
            _check_runtime(staging, digest, spec)
            staging.rename(destination)
    return destination


def _extract_wheel_members(archive, destination, item):
    """Copy only the mapped DLLs and NVIDIA license files out of a wheel."""
    members = item.get('members')
    if not isinstance(members, dict) or not members:
        raise ValueError('Pinned Cohere CUDA runtime has no wheel member map')
    targets = {}
    for member, name in members.items():
        targets[_safe_name(member).as_posix()] = _safe_name(name)
    wheel = _safe_name(item['name']).name
    license_dir = destination / 'licenses' / wheel
    with zipfile.ZipFile(archive) as bundle:
        entries = {info.filename.replace('\\', '/'): info for info in bundle.infolist()}
        for member, name in targets.items():
            info = entries.get(member)
            if info is None:
                raise ValueError(f'Cohere CUDA runtime wheel lacks {member}')
            target = destination.joinpath(*name.parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError('Unsafe Cohere CUDA runtime destination')
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open('wb') as output:
                shutil.copyfileobj(source, output)
        for name, info in entries.items():
            base = PurePosixPath(name).name
            if base.lower().startswith('license'):
                license_dir.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, (license_dir / base).open('wb') as output:
                    shutil.copyfileobj(source, output)


def _check_cuda_deps(destination, digest, spec):
    destination = Path(destination)
    receipt = json.loads((destination / 'receipt.json').read_text(encoding='utf-8'))
    files = receipt.get('files')
    if receipt.get('spec_sha256') != digest or not isinstance(files, dict) or not files:
        raise ValueError('Invalid Cohere CUDA runtime receipt')
    missing = [name for name in CUDA_DEPS_DLLS if name not in files]
    if missing:
        raise ValueError('Cohere CUDA 12 runtime is incomplete: ' + ', '.join(missing))
    expected = spec.get('receipt_sha256')
    if expected:
        actual = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if actual != expected:
            raise ValueError('Cohere CUDA runtime receipt does not match pinned NVIDIA files')
    actual_files = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file()}
    if actual_files != set(files) | {'receipt.json'}:
        raise ValueError('Unexpected or missing Cohere CUDA runtime files')
    for name, sha in files.items():
        path = _safe_name(name)
        target = destination.joinpath(*path.parts)
        if not target.resolve().is_relative_to(destination.resolve()) or target.is_symlink():
            raise ValueError('Unsafe Cohere CUDA runtime receipt path')
        verify(target, sha)


def install_cuda_deps(app_dir, progress_callback=None):
    """Vendor the pinned CUDA 12 runtime that ggml-cuda.dll imports."""
    spec = cuda_deps_spec()
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    root = Path(app_dir) / '.tools' / 'runtimes' / 'cohere'
    destination = root / CUDA_DEPS
    with _setup_lock(app_dir, LOCK_NAME):
        if destination.exists():
            _check_cuda_deps(destination, digest, spec)
            return destination
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.install-', dir=root) as temp:
            temp = Path(temp)
            staging = temp / CUDA_DEPS
            staging.mkdir()
            for index, item in enumerate(spec['archives']):
                archive = temp / ('archive-' + str(index))
                _download(item['url'], archive, item['size_bytes'], item['sha256'], progress_callback)
                _extract_wheel_members(archive, staging, item)
            files = {}
            for path in staging.rglob('*'):
                if path.is_file():
                    with path.open('rb') as stream:
                        files[path.relative_to(staging).as_posix()] = file_digest(stream).hexdigest()
            missing = [name for name in CUDA_DEPS_DLLS if name not in files]
            if missing:
                raise ValueError('Cohere CUDA runtime is missing ' + ', '.join(missing))
            if 'receipt.json' in files:
                raise ValueError('Cohere CUDA runtime archive contains reserved receipt')
            (staging / 'receipt.json').write_text(
                json.dumps({'spec_sha256': digest, 'files': files}, indent=2), encoding='utf-8')
            _check_cuda_deps(staging, digest, spec)
            staging.rename(destination)
    return destination


def fetch(artifact, app_dir, progress_callback=None):
    catalog = json.loads(Path(__file__).with_name('artifacts.json').read_text(encoding='utf-8'))
    if artifact not in catalog['files']:
        raise ValueError(f'Unknown Cohere artifact: {artifact}')
    spec = catalog['files'][artifact]
    name = spec['path']
    if len(_safe_name(name).parts) != 1:
        raise ValueError('Unsafe model filename')
    repo = spec.get('repo_id', catalog['repo_id'])
    revision = spec.get('revision', catalog['revision'])
    url = ('https://huggingface.co/' + urllib.parse.quote(repo, safe='/') + '/resolve/'
           + urllib.parse.quote(revision, safe='') + '/' + urllib.parse.quote(name, safe=''))
    root = Path(app_dir) / '.tools' / 'models' / 'cohere'
    destination = root / name
    with _setup_lock(app_dir, LOCK_NAME):
        if destination.exists():
            if destination.stat().st_size != spec['size']:
                raise ValueError('Cohere model size mismatch')
            verify(destination, spec['sha256'])
            return destination
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.download-', dir=root) as temp:
            staged = Path(temp) / name
            _download(url, staged, spec['size'], spec['sha256'], progress_callback)
            staged.replace(destination)
    return destination
