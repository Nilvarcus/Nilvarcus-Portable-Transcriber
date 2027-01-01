"""Pinned, app-local Orukeet setup; inference never downloads anything."""
import contextlib
import hashlib
import json
import os
import platform
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile


def file_digest(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    return digest


def verify(path, expected):
    with Path(path).open('rb') as stream:
        if file_digest(stream).hexdigest() != expected:
            raise ValueError(f'SHA-256 mismatch: {Path(path).name}')


def resolve_device(device):
    if device not in ('auto', 'cpu', 'cuda', 'metal', 'vulkan'):
        raise ValueError(f'Invalid Orukeet device: {device}')
    if device != 'auto':
        return device
    if sys.platform == 'darwin' and platform.machine().lower() in ('arm64', 'aarch64'):
        return 'metal'
    if shutil.which('nvidia-smi'):
        try:
            if subprocess.run(['nvidia-smi', '-L'], capture_output=True, timeout=5).returncode == 0:
                return 'cuda'
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 'cpu'


def runtime_spec(device):
    arch = platform.machine().lower()
    arch = 'arm64' if arch in ('arm64', 'aarch64') else 'x86_64' if arch in ('amd64', 'x86_64') else arch
    tag = ('win_amd64' if sys.platform == 'win32' and arch == 'x86_64' else
           'macos_' + arch if sys.platform == 'darwin' else
           'linux_' + ('aarch64' if arch == 'arm64' else arch) if sys.platform == 'linux' else 'unsupported')
    catalog = json.loads(Path(__file__).with_name('native_runtimes.json').read_text(encoding='utf-8'))
    try:
        return catalog['asr-nvidia-' + device]['platforms'][tag]
    except KeyError:
        raise ValueError(f'No pinned {device} runtime for {sys.platform}/{arch}') from None


@contextlib.contextmanager
def _setup_lock(app_dir, lock_name='orukeet-setup.lock'):
    root = Path(app_dir) / '.tools'
    root.mkdir(parents=True, exist_ok=True)
    with (root / lock_name).open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b'0')
                lock.flush()
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (13, 11, 35, 36):
                        raise
                    time.sleep(.1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _download(url, destination, size, sha, progress_callback):
    if progress_callback:
        progress_callback('Downloading ' + Path(urllib.parse.urlsplit(url).path).name)
    digest = hashlib.sha256()
    count = 0
    next_percent = 10
    with urllib.request.urlopen(url, timeout=60) as response, destination.open('wb') as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            count += len(block)
            if count > size:
                raise ValueError('Download size mismatch')
            digest.update(block)
            output.write(block)
            if progress_callback and size and count * 100 >= next_percent * size:
                progress_callback(f'Downloading {destination.name}: {min(100, count * 100 // size)}%')
                next_percent = (count * 100 // size // 10 + 1) * 10
    if count != size:
        raise ValueError('Download size mismatch')
    if digest.hexdigest() != sha:
        raise ValueError('Download SHA-256 mismatch')


def _safe_name(name):
    path = PurePosixPath(name.replace('\\', '/'))
    if not name or path.is_absolute() or '..' in path.parts or ':' in str(path):
        raise ValueError('Unsafe archive member')
    return path


def _extract(archive, destination):
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                _safe_name(info.filename)
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ValueError('Unsafe ZIP member type')
            bundle.extractall(destination)
    else:
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                _safe_name(member.name)
                if not (member.isfile() or member.isdir()):
                    raise ValueError('Unsafe TAR member type')
            bundle.extractall(destination)


# SHA-256 of canonical per-file hash maps derived from the verified v0.1.0
# Windows x64 archives. This anchors the receipt, not just the archive download.
_WINDOWS_FILE_MAPS = {
    '5e4ea81046012edcd77fd8848de8eefb5a4ba38cc26f52eb544ab184695a75d6': 'd4758b639342129518594c222850efd1b34f19a1d1fe6585371613d618e39062',
    'ba024204e76ca2fa4eefa8787506c3c49e418147f627f60cf9206a582b60089c': 'dd78e804b17542e76bbb2f738d4a5bfa2e7e2c05a72007bcce2b4caf3b2951c1',
}


def _check_runtime(destination, digest, spec):
    receipt = json.loads((destination / 'receipt.json').read_text(encoding='utf-8'))
    files = receipt.get('files')
    if receipt.get('spec_sha256') != digest or not isinstance(files, dict) or not files:
        raise ValueError('Invalid runtime receipt')
    archives = spec.get('archives', [])
    expected = _WINDOWS_FILE_MAPS.get(archives[0]['sha256']) if len(archives) == 1 else None
    if expected:
        actual = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if actual != expected:
            raise ValueError('Runtime receipt does not match pinned SDK files')
        actual_files = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file()}
        if actual_files != set(files) | {'receipt.json'}:
            raise ValueError('Unexpected or missing runtime files')
    for name, sha in files.items():
        path = _safe_name(name)
        target = destination.joinpath(*path.parts)
        if not target.resolve().is_relative_to(destination.resolve()) or target.is_symlink():
            raise ValueError('Unsafe runtime receipt path')
        verify(target, sha)


def install_runtime(device, app_dir, progress_callback=None):
    spec = runtime_spec(device)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    root = Path(app_dir) / '.tools' / 'runtimes' / 'orukeet'
    destination = root / device
    with _setup_lock(app_dir):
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
            if not any(Path(name).name.startswith(('libnemo_speech_asr_c.', 'nemo_speech_asr_c.')) for name in files):
                raise ValueError('Runtime archive lacks the native speech library')
            if 'receipt.json' in files:
                raise ValueError('Runtime archive contains reserved receipt')
            (staging / 'receipt.json').write_text(json.dumps({'spec_sha256': digest, 'files': files}, indent=2), encoding='utf-8')
            _check_runtime(staging, digest, spec)
            staging.rename(destination)
    return destination


def fetch(artifact, app_dir, progress_callback=None):
    catalog = json.loads(Path(__file__).with_name('artifacts.json').read_text(encoding='utf-8'))
    if artifact not in catalog['files']:
        raise ValueError(f'Unknown Orukeet artifact: {artifact}')
    spec = catalog['files'][artifact]
    name = spec['path']
    if len(_safe_name(name).parts) != 1:
        raise ValueError('Unsafe model filename')
    repo = spec.get('repo_id', catalog['repo_id'])
    revision = spec.get('revision', catalog['revision'])
    url = 'https://huggingface.co/' + urllib.parse.quote(repo, safe='/') + '/resolve/' + urllib.parse.quote(revision, safe='') + '/' + urllib.parse.quote(name, safe='')
    root = Path(app_dir) / '.tools' / 'models' / 'orukeet'
    destination = root / name
    with _setup_lock(app_dir):
        if destination.exists():
            if destination.stat().st_size != spec['size']:
                raise ValueError('Model size mismatch')
            verify(destination, spec['sha256'])
            return destination
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.download-', dir=root) as temp:
            staged = Path(temp) / name
            _download(url, staged, spec['size'], spec['sha256'], progress_callback)
            staged.replace(destination)
    return destination
