import json
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app_storage import DEFAULT_SETTINGS, HistoryStore, SettingsStore, SettingsWarning, StorageError, Transcription


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_settings_defaults_roundtrip_and_invalid_preservation(self):
        path = self.root / 'nested' / 'settings.json'
        store = SettingsStore(path)
        self.assertEqual(store.load(), DEFAULT_SETTINGS)
        self.assertFalse(path.exists())
        path.parent.mkdir()
        for content in ('{broken', '{"version": 9, "settings": {}}', '{"version": true, "settings": {}}'):
            path.write_text(content, encoding='utf-8')
            with self.assertWarns(SettingsWarning):
                self.assertEqual(store.load(), DEFAULT_SETTINGS)
            self.assertEqual(path.read_text(encoding='utf-8'), content)
        settings = dict(DEFAULT_SETTINGS, prompt='ääni 音')
        store.save(settings)
        self.assertEqual(store.load(), settings)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'version': 1, 'settings': settings})
        with self.assertRaises(StorageError):
            store.save(dict(settings, vtt=1))
        self.assertEqual(store.load(), settings)

    def test_settings_validation_and_device_identity(self):
        store = SettingsStore(self.root / 'settings.json')
        identity = json.dumps(['Windows WASAPI', 'Mikrofoni 音'], ensure_ascii=False)
        settings = dict(DEFAULT_SETTINGS, input_device=identity, model='orukeet', device='cuda')
        store.save(settings)
        self.assertEqual(store.load(), settings)
        for changes in ({'model': 'unknown'}, {'device': 'gpu'}, {'input_device': 'microphone'},
                        {'input_device': '["name"]'}, {'input_device': '["", "name"]'}):
            with self.assertRaises(StorageError):
                store.save(dict(settings, **changes))
        self.assertEqual(store.load(), settings)
        # The native Cohere Nano id is a first-class saved model choice.
        cohere = dict(settings, model='cohere-nano')
        store.save(cohere)
        self.assertEqual(store.load(), cohere)

    def test_atomic_failure_preserves_original(self):
        path = self.root / 'settings.json'
        store = SettingsStore(path)
        store.save(DEFAULT_SETTINGS)
        before = path.read_bytes()
        with mock.patch('app_storage.os.replace', side_effect=OSError('failure')):
            with self.assertRaises(StorageError):
                store.save(dict(DEFAULT_SETTINGS, prompt='new'))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.settings-*.tmp')), [])

    def test_history_retry_pagination_delete(self):
        store = HistoryStore(self.root / 'history.sqlite')
        now = datetime(2025, 1, 1, tzinfo=timezone(timedelta(hours=2)))
        older = Transcription(str(uuid4()), now, 1.5, 'Suomi 音')
        newer = Transcription(str(uuid4()), now + timedelta(seconds=1), 2, 'hello')
        store.save(older)
        store.save(older)
        store.save(newer)
        self.assertEqual(store.list(limit=1)[0].id, newer.id)
        loaded = store.list(limit=1, offset=1)[0]
        self.assertEqual(loaded.text, older.text)
        self.assertEqual(loaded.captured_at, now.astimezone(timezone.utc))
        with self.assertRaises(StorageError):
            store.save(Transcription(older.id, now, 1.5, 'changed'))
        self.assertEqual(len(store.list()), 2)
        self.assertTrue(store.delete(older.id))
        self.assertFalse(store.delete(older.id))
        for kwargs in ({'limit': 0}, {'offset': -1}, {'limit': True}):
            with self.assertRaises(StorageError):
                store.list(**kwargs)
        with self.assertRaises(StorageError):
            store.save(Transcription(str(uuid4()), datetime.now(), 0, 'x'))

    def test_existing_database_never_reset(self):
        path = self.root / 'history.sqlite'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE valuable (value TEXT)')
            db.execute("INSERT INTO valuable VALUES ('keep')")
        with self.assertRaises(StorageError):
            HistoryStore(path)
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual(db.execute('SELECT value FROM valuable').fetchone(), ('keep',))
            db.execute('PRAGMA user_version = 99')
        with self.assertRaises(StorageError):
            HistoryStore(path)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('SELECT value FROM valuable').fetchone(), ('keep',))


if __name__ == '__main__':
    unittest.main()
