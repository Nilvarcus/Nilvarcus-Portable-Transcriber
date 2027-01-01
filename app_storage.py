"""Portable settings and transcription history; callers supply storage paths."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid
import warnings


class StorageError(Exception):
    """Storage could not be read, written, or safely interpreted."""


class SettingsWarning(UserWarning):
    """Settings are invalid; defaults are being used without changing the file."""


DEFAULT_SETTINGS = {"model": "large-v3", "device": "auto", "prompt": "", "vtt": False, "input_device": "default"}
SETTINGS_VERSION = 1
DATABASE_VERSION = 1


def _validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) != set(DEFAULT_SETTINGS):
        raise ValueError("settings must contain exactly the documented keys")
    for key in ("model", "device", "prompt", "input_device"):
        if not isinstance(settings[key], str) or (key != "prompt" and not settings[key]):
            raise ValueError(f"invalid {key}")
    if settings["model"] not in {"large-v3", "turbo", "orukeet", "cohere-nano"}:
        raise ValueError("unsupported model")
    if settings["device"] not in {"auto", "cpu", "cuda"}:
        raise ValueError("unsupported device")
    if settings["input_device"] != "default":
        try:
            identity = json.loads(settings["input_device"])
        except (ValueError, TypeError) as exc:
            raise ValueError("input_device must be 'default' or a JSON array [host API, name]") from exc
        if not isinstance(identity, list) or len(identity) != 2 or any(not isinstance(part, str) or not part.strip() for part in identity):
            raise ValueError("input_device must contain nonempty host API and name strings")
    if type(settings["vtt"]) is not bool:
        raise ValueError("vtt must be a boolean")
    return dict(settings)


class SettingsStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict) or set(data) != {"version", "settings"} or type(data["version"]) is not int or data["version"] != SETTINGS_VERSION:
                raise ValueError("unsupported or invalid settings version/format")
            return _validate_settings(data["settings"])
        except FileNotFoundError:
            return dict(DEFAULT_SETTINGS)
        except (ValueError, UnicodeError) as exc:
            warnings.warn(f"Invalid settings at {self.path}: {exc}; using defaults", SettingsWarning, stacklevel=2)
            return dict(DEFAULT_SETTINGS)
        except OSError as exc:
            raise StorageError(f"Cannot read settings {self.path}: {exc}") from exc

    def save(self, settings):
        try:
            validated = _validate_settings(settings)
        except ValueError as exc:
            raise StorageError(f"Invalid settings: {exc}") from exc
        temp_name = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, prefix=".settings-", suffix=".tmp", delete=False) as stream:
                temp_name = stream.name
                json.dump({"version": SETTINGS_VERSION, "settings": validated}, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
            temp_name = None
        except OSError as exc:
            raise StorageError(f"Cannot save settings {self.path}: {exc}") from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass


@dataclass(frozen=True)
class Transcription:
    id: str
    captured_at: datetime
    duration_seconds: float
    text: str


class HistoryStore:
    def __init__(self, path):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                    if tables:
                        raise StorageError("Unversioned database is not empty; refusing to initialize")
                    db.execute("CREATE TABLE transcriptions (id TEXT PRIMARY KEY, captured_at TEXT NOT NULL, duration_seconds REAL NOT NULL, text TEXT NOT NULL)")
                    db.execute(f"PRAGMA user_version = {DATABASE_VERSION}")
                elif version != DATABASE_VERSION:
                    raise StorageError(f"Unsupported database version {version}")
                else:
                    db.execute("SELECT id, captured_at, duration_seconds, text FROM transcriptions LIMIT 0")
        except (sqlite3.Error, OSError) as exc:
            raise StorageError(f"Cannot initialize history {self.path}: {exc}") from exc

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(str(self.path))
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, entry):
        if not isinstance(entry, Transcription):
            raise StorageError("entry must be a Transcription")
        try:
            identifier = str(uuid.UUID(entry.id))
            if not isinstance(entry.captured_at, datetime) or entry.captured_at.tzinfo is None or entry.captured_at.utcoffset() is None:
                raise ValueError("captured_at must be timezone-aware")
            captured = entry.captured_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
            if isinstance(entry.duration_seconds, bool) or not isinstance(entry.duration_seconds, (float, int)) or not math.isfinite(entry.duration_seconds) or entry.duration_seconds < 0:
                raise ValueError("duration_seconds must be finite and nonnegative")
            if not isinstance(entry.text, str):
                raise ValueError("text must be a string")
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise StorageError(f"Invalid transcription: {exc}") from exc
        try:
            with self._connect() as db:
                cursor = db.execute("INSERT OR IGNORE INTO transcriptions (id, captured_at, duration_seconds, text) VALUES (?, ?, ?, ?)", (identifier, captured, entry.duration_seconds, entry.text))
                if not cursor.rowcount:
                    existing = db.execute("SELECT captured_at, duration_seconds, text FROM transcriptions WHERE id = ?", (identifier,)).fetchone()
                    if existing != (captured, entry.duration_seconds, entry.text):
                        raise StorageError(f"Transcription ID {identifier} already exists with different data")
        except sqlite3.Error as exc:
            raise StorageError(f"Cannot save transcription: {exc}") from exc

    def list(self, limit=50, offset=0):
        if type(limit) is not int or limit <= 0 or type(offset) is not int or offset < 0:
            raise StorageError("limit must be positive and offset must be nonnegative integers")
        try:
            with self._connect() as db:
                rows = db.execute("SELECT id, captured_at, duration_seconds, text FROM transcriptions ORDER BY captured_at DESC, id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
            return [Transcription(row[0], datetime.fromisoformat(row[1]), row[2], row[3]) for row in rows]
        except (sqlite3.Error, ValueError, TypeError, OverflowError) as exc:
            raise StorageError(f"Cannot list transcriptions: {exc}") from exc

    def delete(self, identifier):
        try:
            identifier = str(uuid.UUID(identifier))
            with self._connect() as db:
                return db.execute("DELETE FROM transcriptions WHERE id = ?", (identifier,)).rowcount > 0
        except (ValueError, TypeError, AttributeError, sqlite3.Error) as exc:
            raise StorageError(f"Cannot delete transcription: {exc}") from exc
