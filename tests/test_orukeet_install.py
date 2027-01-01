import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock
import zipfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orukeet_native import install


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return data.getvalue()


class InstallerTests(unittest.TestCase):
    def test_model_pinned_download_and_offline_reuse(self):
        data = b'model'
        for precision in ('q8', 'f16'):
            with self.subTest(precision=precision), tempfile.TemporaryDirectory() as temp:
                name = f'model-{precision}.gguf'
                catalog = {'repo_id': 'oruk/orukeet', 'revision': 'abc', 'files': {
                    precision: {'path': name, 'size': len(data), 'sha256': sha(data)}}}
                with mock.patch.object(install.json, 'loads', return_value=catalog), mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)) as open_url:
                    path = install.fetch(precision, temp)
                    self.assertEqual(path, Path(temp) / '.tools/models/orukeet' / name)
                    self.assertEqual(open_url.call_args.args[0], f'https://huggingface.co/oruk/orukeet/resolve/abc/{name}')
                    open_url.side_effect = AssertionError('network used')
                    self.assertEqual(install.fetch(precision, temp), path)
                    path.write_bytes(b'wrong')
                    with self.assertRaisesRegex(ValueError, 'SHA-256'):
                        install.fetch(precision, temp)

    def test_f16_download_with_q8_only_cache_and_corruption(self):
        q8, f16 = b'q8-model', b'f16-model'
        catalog = {'repo_id': 'oruk/orukeet', 'revision': 'abc', 'files': {
            'q8': {'path': 'q8.gguf', 'size': len(q8), 'sha256': sha(q8)},
            'f16': {'path': 'f16.gguf', 'size': len(f16), 'sha256': sha(f16)}}}
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(install.json, 'loads', return_value=catalog):
            root = Path(temp) / '.tools/models/orukeet'
            root.mkdir(parents=True)
            (root / 'q8.gguf').write_bytes(q8)
            with mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(b'x' * len(f16))):
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    install.fetch('f16', temp)
            self.assertFalse((root / 'f16.gguf').exists())
            self.assertEqual((root / 'q8.gguf').read_bytes(), q8)
            with mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(f16)) as open_url:
                self.assertEqual(install.fetch('f16', temp), root / 'f16.gguf')
                self.assertIn('f16.gguf', open_url.call_args.args[0])
            (root / 'f16.gguf').write_bytes(b'bad-size')
            with self.assertRaisesRegex(ValueError, 'size'):
                install.fetch('f16', temp)
            self.assertEqual((root / 'q8.gguf').read_bytes(), q8)

    def test_runtime_install_reuse_and_integrity(self):
        data = archive({'sdk/bin/nemo_speech_asr_c.dll': b'dll', 'sdk/LICENSE': b'notice'})
        spec = {'archives': [{'url': 'https://example.invalid/sdk.zip', 'size_bytes': len(data), 'sha256': sha(data)}]}
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(install, 'runtime_spec', return_value=spec), mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)) as open_url:
            path = install.install_runtime('cpu', temp)
            self.assertEqual(path, Path(temp) / '.tools/runtimes/orukeet/cpu')
            self.assertEqual((path / 'LICENSE').read_bytes(), b'notice')
            open_url.side_effect = AssertionError('network used')
            self.assertEqual(install.install_runtime('cpu', temp), path)
            (path / 'LICENSE').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install.install_runtime('cpu', temp)

    def test_bad_download_does_not_install(self):
        data = b'bad'
        spec = {'archives': [{'url': 'https://example.invalid/sdk.zip', 'size_bytes': len(data), 'sha256': sha(b'good')}]}
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(install, 'runtime_spec', return_value=spec), mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install.install_runtime('cpu', temp)
            self.assertFalse((Path(temp) / '.tools/runtimes/orukeet/cpu').exists())

    def test_unsafe_zip_members(self):
        for name in ('../escape', '/absolute', 'C:/escape', '..\\escape'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / 'bad.zip'
                path.write_bytes(archive({name: b'x'}))
                with self.assertRaises(ValueError):
                    install._extract(path, Path(temp) / 'out')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'link.zip'
            info = zipfile.ZipInfo('link')
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(path, 'w') as bundle:
                bundle.writestr(info, 'target')
            with self.assertRaises(ValueError):
                install._extract(path, Path(temp) / 'out')

    def test_receipt_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'receipt.json').write_text(json.dumps({'spec_sha256': 'x', 'files': {'../escape': 'x'}}))
            with self.assertRaises(ValueError):
                install._check_runtime(path, 'x', {})


if __name__ == '__main__':
    unittest.main()
