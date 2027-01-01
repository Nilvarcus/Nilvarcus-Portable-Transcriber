"""Pin integrity, receipt verification, archive safety and locking for Cohere setup."""
import hashlib
import io
import json
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cohere_native import install
from orukeet_native import install as orukeet_install


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return data.getvalue()


class CohereInstallerTests(unittest.TestCase):
    def test_pins_are_well_formed(self):
        catalog = json.loads((Path(install.__file__).with_name('artifacts.json')).read_text(encoding='utf-8'))
        self.assertEqual(catalog['repo_id'], 'handy-computer/cohere-transcribe-2.0-nano-gguf')
        self.assertRegex(catalog['revision'], r'^[0-9a-f]{40}$')
        self.assertIn(install.MODEL_ARTIFACT, catalog['files'])
        spec = catalog['files'][install.MODEL_ARTIFACT]
        self.assertEqual(spec['path'], 'cohere-transcribe-2.0-nano-Q8_0.gguf')
        self.assertRegex(spec['sha256'], r'^[0-9a-f]{64}$')
        self.assertGreater(spec['size'], 100_000_000)

        runtimes = json.loads((Path(install.__file__).with_name('native_runtimes.json')).read_text(encoding='utf-8'))
        self.assertEqual(set(runtimes), {'cpu', 'cuda', 'cuda-deps'})
        for device in ('cpu', 'cuda'):
            platform_spec = runtimes[device]['platforms']['win_amd64']
            self.assertEqual(platform_spec['version'], install.RUNTIME_VERSION)
            self.assertEqual(len(platform_spec['archives']), 1)
            item = platform_spec['archives'][0]
            self.assertRegex(item['sha256'], r'^[0-9a-f]{64}$')
            self.assertGreater(item['size_bytes'], 1_000_000)
            self.assertIn(item['name'], item['url'])
            self.assertIn(f"transcribe-native-{install.RUNTIME_VERSION}-", item['url'])
            self.assertIn(item['sha256'], install._WINDOWS_FILE_MAPS,
                          f'{device} archive has no pinned per-file receipt map')

        deps = runtimes['cuda-deps']['platforms']['win_amd64']
        self.assertEqual(len(deps['archives']), 2)
        self.assertRegex(deps['receipt_sha256'], r'^[0-9a-f]{64}$')
        mapped = {}
        for item in deps['archives']:
            self.assertRegex(item['sha256'], r'^[0-9a-f]{64}$')
            self.assertGreater(item['size_bytes'], 1_000_000)
            self.assertTrue(item['name'].endswith('.whl'))
            self.assertTrue(item['url'].startswith('https://files.pythonhosted.org/'), item['url'])
            self.assertTrue(item['url'].endswith(item['name']))
            self.assertIn('nvidia', item['name'])
            self.assertIn('_cu12-', item['name'])
            self.assertEqual(item['extract'], 'wheel')
            mapped.update(item['members'])
        self.assertEqual(set(mapped.values()), set(install.CUDA_DEPS_DLLS))
        for source in mapped:
            self.assertRegex(source, r'^nvidia/(cuda_runtime|cublas)/bin/[A-Za-z0-9]+_12\.dll$')

    def test_device_catalog_errors(self):
        self.assertEqual(install.runtime_spec('cpu')['archives'][0]['name'],
                         'transcribe-native-0.6.0-windows-x86_64-cpu-vulkan.tar.gz')
        with self.assertRaisesRegex(ValueError, 'Cohere runtime'):
            install.runtime_spec('metal')
        # The wheel catalog is not a device runtime; it has its own spec reader.
        with self.assertRaisesRegex(ValueError, 'No Cohere runtime for device'):
            install.runtime_spec(install.CUDA_DEPS)
        self.assertEqual(len(install.cuda_deps_spec()['archives']), 2)
        for bad in ('auto-cuda', 'gpu', 'metal', ''):
            with self.assertRaisesRegex(ValueError, 'Invalid Cohere device'):
                install.resolve_device(bad)
        self.assertIn(install.resolve_device('auto'), ('cpu', 'cuda'))

    def test_model_pinned_download_and_offline_reuse(self):
        data = b'model'
        catalog = {'repo_id': 'org/repo', 'revision': 'a' * 40, 'files': {
            install.MODEL_ARTIFACT: {'path': 'cohere.gguf', 'size': len(data), 'sha256': sha(data)}}}
        with self.subTest(), tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install.json, 'loads', return_value=catalog), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)) as open_url:
            path = install.fetch(install.MODEL_ARTIFACT, temp)
            self.assertEqual(path, Path(temp) / '.tools/models/cohere' / 'cohere.gguf')
            self.assertEqual(open_url.call_args.args[0],
                             f'https://huggingface.co/org/repo/resolve/{"a" * 40}/cohere.gguf')
            open_url.side_effect = AssertionError('network used')
            self.assertEqual(install.fetch(install.MODEL_ARTIFACT, temp), path)
            path.write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install.fetch(install.MODEL_ARTIFACT, temp)

    def test_model_size_mismatch_and_unknown_artifact(self):
        data = b'model'
        catalog = {'repo_id': 'org/repo', 'revision': 'abc', 'files': {
            install.MODEL_ARTIFACT: {'path': 'cohere.gguf', 'size': 999, 'sha256': sha(data)}}}
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(install.json, 'loads', return_value=catalog):
            root = Path(temp) / '.tools/models/cohere'
            root.mkdir(parents=True)
            (root / 'cohere.gguf').write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'size'):
                install.fetch(install.MODEL_ARTIFACT, temp)
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(ValueError, 'Unknown Cohere artifact'):
            install.fetch('f16', temp)

    def _runtime_fixtures(self):
        data = archive({'runtime/transcribe.dll': b'dll', 'runtime/licenses/LICENSE': b'mit'})
        spec = {'archives': [{'url': 'https://example.invalid/runtime.zip',
                              'size_bytes': len(data), 'sha256': sha(data)}]}
        return data, spec

    def test_runtime_install_reuse_and_integrity(self):
        data, spec = self._runtime_fixtures()
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)) as open_url:
            path = install.install_runtime('cpu', temp)
            self.assertEqual(path, Path(temp) / '.tools/runtimes/cohere/cpu')
            self.assertEqual((path / 'transcribe.dll').read_bytes(), b'dll')
            self.assertEqual((path / 'licenses/LICENSE').read_bytes(), b'mit')
            open_url.side_effect = AssertionError('network used')
            self.assertEqual(install.install_runtime('cpu', temp), path)
            (path / 'transcribe.dll').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install.install_runtime('cpu', temp)

    def test_runtime_receipt_file_set_matches_pinned_map(self):
        data, spec = self._runtime_fixtures()
        files = {'transcribe.dll': sha(b'dll'), 'licenses/LICENSE': sha(b'mit')}
        canonical = sha(json.dumps(files, sort_keys=True, separators=(',', ':')).encode())
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.dict(install._WINDOWS_FILE_MAPS, {sha(data): canonical}), \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            path = install.install_runtime('cuda', temp)
            # An extra planted file must break the exact file-set check.
            (path / 'planted.dll').write_bytes(b'x')
            with self.assertRaisesRegex(ValueError, 'Unexpected or missing Cohere runtime files'):
                install.install_runtime('cuda', temp)
            (path / 'planted.dll').unlink()
            # A receipt rewritten to match the planted payload is still rejected.
            receipt = json.loads((path / 'receipt.json').read_text(encoding='utf-8'))
            receipt['files']['planted.dll'] = sha(b'x')
            (path / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
            (path / 'planted.dll').write_bytes(b'x')
            with self.assertRaisesRegex(ValueError, 'pinned SDK files'):
                install.install_runtime('cuda', temp)

    def test_runtime_without_library_rejected(self):
        data = archive({'runtime/other.dll': b'dll'})
        spec = {'archives': [{'url': 'https://example.invalid/runtime.zip',
                              'size_bytes': len(data), 'sha256': sha(data)}]}
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            with self.assertRaisesRegex(ValueError, 'lacks the transcribe.cpp library'):
                install.install_runtime('cpu', temp)
            self.assertFalse((Path(temp) / '.tools/runtimes/cohere/cpu').exists())

    def test_reserved_receipt_rejected(self):
        data = archive({'runtime/transcribe.dll': b'dll', 'runtime/receipt.json': b'{}'})
        spec = {'archives': [{'url': 'https://example.invalid/runtime.zip',
                              'size_bytes': len(data), 'sha256': sha(data)}]}
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            with self.assertRaisesRegex(ValueError, 'reserved receipt'):
                install.install_runtime('cpu', temp)

    def test_bad_download_does_not_install(self):
        data = b'bad'
        spec = {'archives': [{'url': 'https://example.invalid/runtime.zip',
                              'size_bytes': len(data), 'sha256': sha(b'good')}]}
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install.install_runtime('cpu', temp)
            self.assertFalse((Path(temp) / '.tools/runtimes/cohere/cpu').exists())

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

    def test_lock_isolation_and_orukeet_default(self):
        with tempfile.TemporaryDirectory() as temp:
            with orukeet_install._setup_lock(temp):
                pass
            self.assertTrue((Path(temp) / '.tools/orukeet-setup.lock').exists())
            self.assertFalse((Path(temp) / '.tools/cohere-setup.lock').exists())
            with install._setup_lock(temp, install.LOCK_NAME):
                pass
            self.assertTrue((Path(temp) / '.tools/cohere-setup.lock').exists())
            self.assertEqual(orukeet_install._setup_lock.__wrapped__.__defaults__, ('orukeet-setup.lock',))
            self.assertEqual(install.LOCK_NAME, 'cohere-setup.lock')

    def test_runtime_flow_uses_cohere_lock(self):
        data, spec = self._runtime_fixtures()
        real = install._setup_lock
        calls = []

        def spy(app_dir, lock_name=install.LOCK_NAME):
            calls.append(lock_name)
            return real(app_dir, lock_name)

        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, '_setup_lock', side_effect=spy), \
             mock.patch.object(install, 'runtime_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            install.install_runtime('cpu', temp)
        self.assertEqual(calls, ['cohere-setup.lock'], calls)

    def test_fetch_uses_cohere_lock(self):
        data = b'model'
        catalog = {'repo_id': 'org/repo', 'revision': 'abc', 'files': {
            install.MODEL_ARTIFACT: {'path': 'cohere.gguf', 'size': len(data), 'sha256': sha(data)}}}
        real = install._setup_lock
        calls = []

        def spy(app_dir, lock_name=install.LOCK_NAME):
            calls.append(lock_name)
            return real(app_dir, lock_name)

        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(install, '_setup_lock', side_effect=spy), \
             mock.patch.object(install.json, 'loads', return_value=catalog), \
             mock.patch.object(install.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
            install.fetch(install.MODEL_ARTIFACT, temp)
        self.assertEqual(calls, ['cohere-setup.lock'], calls)


CUDART_WHEEL = 'nvidia_cuda_runtime_cu12-12.9.79-py3-none-win_amd64.whl'
CUBLAS_WHEEL = 'nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl'


class CudaDepsInstallerTests(unittest.TestCase):
    """The vendored CUDA 12 runtime that ggml-cuda.dll imports."""

    def _fixtures(self, receipt_sha=None):
        cudart = archive({
            'nvidia/cuda_runtime/bin/cudart64_12.dll': b'cudart',
            'nvidia/cuda_runtime/include/cuda_runtime.h': b'header',
            'nvidia_cuda_runtime_cu12-12.9.79.dist-info/licenses/License.txt': b'cudart-license',
        })
        cublas = archive({
            'nvidia/cublas/bin/cublasLt64_12.dll': b'cublaslt',
            'nvidia/cublas/bin/cublas64_12.dll': b'cublas',
            'nvidia/cublas/bin/nvblas64_12.dll': b'nvblas',
            'nvidia_cublas_cu12-12.9.2.10.dist-info/licenses/License.txt': b'cublas-license',
        })
        spec = {'version': '12.9', 'platform': 'win_amd64', 'archives': [
            {'name': CUDART_WHEEL, 'url': 'https://files.pythonhosted.org/packages/aa/' + CUDART_WHEEL,
             'sha256': sha(cudart), 'size_bytes': len(cudart), 'extract': 'wheel',
             'members': {'nvidia/cuda_runtime/bin/cudart64_12.dll': 'cudart64_12.dll'}},
            {'name': CUBLAS_WHEEL, 'url': 'https://files.pythonhosted.org/packages/bb/' + CUBLAS_WHEEL,
             'sha256': sha(cublas), 'size_bytes': len(cublas), 'extract': 'wheel',
             'members': {'nvidia/cublas/bin/cublasLt64_12.dll': 'cublasLt64_12.dll',
                         'nvidia/cublas/bin/cublas64_12.dll': 'cublas64_12.dll'}},
        ]}
        if receipt_sha:
            spec['receipt_sha256'] = receipt_sha
        return {spec['archives'][0]['url']: cudart, spec['archives'][1]['url']: cublas}, spec

    @staticmethod
    def _expected_files():
        return {
            'cudart64_12.dll': sha(b'cudart'),
            'cublasLt64_12.dll': sha(b'cublaslt'),
            'cublas64_12.dll': sha(b'cublas'),
            'licenses/' + CUDART_WHEEL + '/License.txt': sha(b'cudart-license'),
            'licenses/' + CUBLAS_WHEEL + '/License.txt': sha(b'cublas-license'),
        }

    @staticmethod
    def _canonical(files):
        return sha(json.dumps(files, sort_keys=True, separators=(',', ':')).encode())

    @staticmethod
    def _serve(blobs):
        return lambda url, timeout=None: io.BytesIO(blobs[url])

    def _install(self, temp, spec, blobs):
        with mock.patch.object(install, 'cuda_deps_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen', side_effect=self._serve(blobs)) as open_url:
            return install.install_cuda_deps(temp), open_url

    @staticmethod
    def _recheck(temp, spec):
        """Second start: the same pins must verify offline."""
        with mock.patch.object(install, 'cuda_deps_spec', return_value=spec), \
             mock.patch.object(install.urllib.request, 'urlopen',
                               side_effect=AssertionError('network used')):
            return install.install_cuda_deps(temp)

    def test_install_extracts_only_mapped_members(self):
        blobs, spec = self._fixtures()
        with tempfile.TemporaryDirectory() as temp:
            path, open_url = self._install(temp, spec, blobs)
            self.assertEqual(path, Path(temp) / '.tools/runtimes/cohere/cuda-deps')
            self.assertEqual([call.args[0] for call in open_url.call_args_list],
                             [item['url'] for item in spec['archives']])
            receipt = json.loads((path / 'receipt.json').read_text(encoding='utf-8'))
            self.assertEqual(receipt['files'], self._expected_files())
            self.assertEqual(receipt['spec_sha256'],
                             sha(json.dumps(spec, sort_keys=True).encode()))
            self.assertEqual(sorted(p.name for p in path.iterdir()),
                             ['cublas64_12.dll', 'cublasLt64_12.dll', 'cudart64_12.dll',
                              'licenses', 'receipt.json'])
            self.assertEqual((path / 'cudart64_12.dll').read_bytes(), b'cudart')
            self.assertEqual((path / 'cublasLt64_12.dll').read_bytes(), b'cublaslt')
            self.assertEqual((path / 'cublas64_12.dll').read_bytes(), b'cublas')
            # Unmapped wheel content stays out; NVIDIA licences are kept.
            self.assertFalse((path / 'nvblas64_12.dll').exists())
            self.assertFalse((path / 'cuda_runtime.h').exists())
            self.assertEqual((path / 'licenses' / CUDART_WHEEL / 'License.txt').read_bytes(), b'cudart-license')
            self.assertEqual((path / 'licenses' / CUBLAS_WHEEL / 'License.txt').read_bytes(), b'cublas-license')
            # The device folders are a separate namespace.
            self.assertEqual([p.name for p in path.parent.iterdir()], ['cuda-deps'])

    def test_second_install_uses_no_network(self):
        blobs, spec = self._fixtures()
        with tempfile.TemporaryDirectory() as temp:
            path, open_url = self._install(temp, spec, blobs)
            self.assertEqual(self._recheck(temp, spec), path)

    def test_tampered_dll_and_extra_file_rejected(self):
        blobs, spec = self._fixtures()
        with tempfile.TemporaryDirectory() as temp:
            path, open_url = self._install(temp, spec, blobs)
            (path / 'cudart64_12.dll').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                self._recheck(temp, spec)
            (path / 'cudart64_12.dll').write_bytes(b'cudart')
            (path / 'planted.dll').write_bytes(b'x')
            with self.assertRaisesRegex(ValueError, 'Unexpected or missing Cohere CUDA runtime files'):
                self._recheck(temp, spec)

    def test_receipt_hash_pin_is_enforced(self):
        blobs, spec = self._fixtures(receipt_sha=self._canonical(self._expected_files()))
        with tempfile.TemporaryDirectory() as temp:
            path, open_url = self._install(temp, spec, blobs)
            self.assertEqual(self._recheck(temp, spec), path)
            # A forged receipt that agrees with on-disk content is still rejected.
            receipt = json.loads((path / 'receipt.json').read_text(encoding='utf-8'))
            receipt['files']['cudart64_12.dll'] = sha(b'evil')
            (path / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
            (path / 'cudart64_12.dll').write_bytes(b'evil')
            with self.assertRaisesRegex(ValueError, 'pinned NVIDIA files'):
                self._recheck(temp, spec)

    def test_missing_mapped_member_installs_nothing(self):
        blobs, spec = self._fixtures()
        cublas = archive({'nvidia/cublas/bin/cublasLt64_12.dll': b'cublaslt'})
        spec['archives'][1]['sha256'] = sha(cublas)
        spec['archives'][1]['size_bytes'] = len(cublas)
        blobs[spec['archives'][1]['url']] = cublas
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'lacks nvidia/cublas/bin/cublas64_12.dll'):
                self._install(temp, spec, blobs)
            self.assertFalse((Path(temp) / '.tools/runtimes/cohere/cuda-deps').exists())

    def test_unsafe_mapped_destination_rejected(self):
        blobs, spec = self._fixtures()
        spec['archives'][0]['members'] = {
            'nvidia/cuda_runtime/bin/cudart64_12.dll': '../escape.dll'}
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                self._install(temp, spec, blobs)
            self.assertFalse((Path(temp) / '.tools/runtimes/cohere/cuda-deps').exists())
            self.assertFalse((Path(temp) / '.tools/runtimes/cohere/escape.dll').exists())


if __name__ == '__main__':
    unittest.main()
