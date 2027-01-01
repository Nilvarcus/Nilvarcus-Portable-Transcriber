"""Batch GUI regressions with temporary storage and mocked media/inference."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app_storage
import transcribe_gui
import transcribe_wav


class FakeModel:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class BatchGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app_dir_patch = patch.object(transcribe_gui, 'SCRIPT_DIR', self.tmp.name)
        self.app_dir_patch.start()
        self.app = transcribe_gui.App()
        self.app.withdraw()
        self.app.update()
        self.release_events = []

    def tearDown(self):
        for event in self.release_events:
            event.set()
        worker = getattr(self.app, 'worker', None)
        if worker and worker.is_alive():
            worker.join(timeout=3)
        try:
            for timer in self.app.tk.call('after', 'info'):
                self.app.tk.call('after', 'cancel', timer)
            self.app.destroy()
        finally:
            self.app_dir_patch.stop()
            self.tmp.cleanup()

    def _wait_for_batch_idle(self, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.update()
            worker = self.app.worker
            if not self.app._batch_running and (worker is None or not worker.is_alive()):
                return
            time.sleep(.01)
        self.fail('Batch did not return to idle')

    @staticmethod
    def _select_track(app, ordinal):
        label = next(label for label, value in app._track_choices if value == ordinal)
        app.track_var.set(label)
        app._on_track_pick(label)

    def test_track_selection_refresh_fallback_and_unavailable_states(self):
        self.assertEqual(self.app.track_combo.get(), self.app._track_choices[0][0])
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
        root = Path(self.tmp.name)
        detected = root / 'detected'
        fallback = root / 'fallback'
        audio_only = root / 'audio-only'
        empty = root / 'empty'
        for folder in (detected, fallback, audio_only, empty):
            folder.mkdir()
        (detected / 'movie.mp4').touch()
        (fallback / 'movie.mkv').touch()
        (audio_only / 'voice.wav').touch()
        tracks = [{'index': index, 'codec': 'aac'} for index in range(5)]

        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=tracks):
            self.app.folder_var.set(str(detected))
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 3, 'Track 4 remains the offered default')
            self.assertEqual(self.app.track_combo.cget('state'), 'normal')

            self._select_track(self.app, 1)
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 1, 'explicit pick survives same-folder refresh')

            self._select_track(self.app, None)
            self.app._on_folder_change()
            self.assertIsNone(self.app._current_track_ordinal(), 'explicit Auto survives same-folder refresh')

            self._select_track(self.app, 4)
        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=tracks[:4]):
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 3, 'a removed stream falls back to Track 4')
            self.assertFalse(self.app._track_selected)

        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=None):
            self.app.folder_var.set(str(fallback))
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 3)
            self.assertIn('manual Track 1', self.app.track_info.cget('text'))
            self._select_track(self.app, 2)
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 2, 'manual explicit pick survives refresh')

        self.app.folder_var.set(str(audio_only))
        self.app._on_folder_change()
        self.assertFalse(self.app._track_has_video)
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
        self.assertIn('No video found', self.app.track_info.cget('text'))

        self.app.folder_var.set(str(empty))
        self.app._on_folder_change()
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
        self.assertIn('No supported media files', self.app.track_info.cget('text'))

        missing = root / 'missing'
        self.app.folder_var.set(str(missing))
        self.app._on_folder_change()
        self.assertFalse(self.app._folder_valid)
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
        self.assertEqual(self.app.open_btn.cget('state'), 'disabled')

    def test_batch_preferences_retry_after_write_failure(self):
        store = self.app._settings_store
        real_save = store.save
        attempts = []

        def fail_once(settings):
            attempts.append(dict(settings))
            if len(attempts) == 1:
                raise app_storage.StorageError('read-only settings file')
            return real_save(settings)

        with patch.object(store, 'save', side_effect=fail_once):
            self.app.prompt_var.set('Local council meeting')
            self.app.model_var.set('turbo')
            self.assertEqual(self.app.model_var.get(), 'turbo', 'failed persistence must not block session edits')
            self.assertTrue(self.app._preferences_dirty)
            self.assertIn("couldn’t be saved", self.app.preferences_status.cget('text'))

            # The next edit retries the entire current view, including the
            # pending prompt value and unchanged microphone identity.
            self.app.device_var.set('CPU')

        self.assertEqual(len(attempts), 2)
        self.assertFalse(self.app._preferences_dirty)
        self.assertFalse(self.app._preferences_save_failed)
        self.assertEqual(self.app.preferences_status.cget('text'), '')
        self.assertEqual(store.load(), {
            'model': 'turbo', 'device': 'cpu', 'prompt': 'Local council meeting',
            'vtt': False, 'input_device': 'default',
        })

    def test_prompt_debounce_and_flush(self):
        store = self.app._settings_store
        real_save = store.save
        with patch.object(store, 'save', wraps=real_save) as save:
            self.app.prompt_var.set('Debounced hint')
            self.assertEqual(save.call_count, 0, 'prompt edits should wait for debounce/flush')
            deadline = time.monotonic() + 2
            while save.call_count == 0 and time.monotonic() < deadline:
                self.app.update()
                time.sleep(.02)
            self.assertEqual(save.call_count, 1, 'prompt should autosave after the 500ms debounce')
        self.assertEqual(store.load()['prompt'], 'Debounced hint')

    def test_whisper_worker_snapshot_includes_prompt_and_current_batch_values(self):
        folder = Path(self.tmp.name) / 'whisper-media'
        folder.mkdir()
        media = folder / 'clip.wav'
        media.touch()
        captured = {}

        class UnstartedThread:
            def __init__(self, target, args, daemon):
                captured['target'] = target
                captured['args'] = args
                captured['daemon'] = daemon

            def start(self):
                pass

            def is_alive(self):
                return False

        self.app.folder_var.set(str(folder))
        self.app._on_folder_change()
        self.app.model_var.set('turbo')
        self.app.device_var.set('CPU')
        self.app.vtt_var.set(True)
        self.app.prompt_var.set('Speaker names and local places')
        with patch.object(transcribe_gui, 'check_bootstrap', return_value=(True, '')) as bootstrap, \
             patch.object(transcribe_gui.threading, 'Thread', UnstartedThread):
            self.app._on_transcribe()

        self.assertEqual(captured['args'], (
            [str(media)], True, 'turbo', None, 'Speaker names and local places', 'auto',
        ))
        self.assertTrue(captured['daemon'])
        bootstrap.assert_called_once_with(self.tmp.name, 'turbo')
        self.assertEqual(self.app._settings_store.load(), {
            'model': 'turbo', 'device': 'cpu',
            'prompt': 'Speaker names and local places', 'vtt': True,
            'input_device': 'default',
        }, 'pending prompt edits flush before the worker snapshot')
        self.app.worker = None
        self.app._set_batch_controls(False)

    def test_worker_snapshot_cancel_and_batch_record_exclusion(self):
        folder = Path(self.tmp.name) / 'media'
        folder.mkdir()
        media = folder / 'movie.mp4'
        media.touch()
        streams = [{'index': index, 'codec': 'aac'} for index in range(4)]
        entered = threading.Event()
        release = threading.Event()
        self.release_events.append(release)
        model = FakeModel()
        captured_threads = []
        real_thread = threading.Thread

        class CapturingThread(real_thread):
            def __init__(self, *args, **kwargs):
                captured_threads.append((args, kwargs.copy()))
                super().__init__(*args, **kwargs)

        def blocked_transcribe(path, model_arg, compute, **kwargs):
            self.assertEqual(path, str(media))
            self.assertIs(model_arg, model)
            self.assertEqual(kwargs['write_vtt_flag'], True)
            self.assertEqual(kwargs['stream_index'], 1)
            entered.set()
            if not release.wait(5):
                raise AssertionError('test did not release fake transcription')
            return True

        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=streams), \
             patch.object(transcribe_gui, 'check_bootstrap', return_value=(True, '')) as bootstrap, \
             patch.object(transcribe_gui, 'ensure_ffmpeg', return_value=True), \
             patch.object(transcribe_wav, 'load_model', return_value=(model, 'cuda')) as load_model, \
             patch.object(transcribe_wav, 'transcribe_file', side_effect=blocked_transcribe) as transcribe_file:
            self.app.folder_var.set(str(folder))
            self.app._on_folder_change()
            self._select_track(self.app, 1)
            self.app.model_var.set('orukeet')
            self.app.device_var.set('NVIDIA GPU')
            self.app.vtt_var.set(True)
            self.app.prompt_var.set('Ignored by Orukeet')

            with patch.object(transcribe_gui.threading, 'Thread', CapturingThread):
                self.app._on_transcribe()
            self.assertTrue(entered.wait(5), 'fake worker did not reach inference')
            worker_args = captured_threads[0][1]['args']
            self.assertEqual(worker_args, ([str(media)], True, 'orukeet', 1, '', 'cuda'))
            bootstrap.assert_called_once_with(self.tmp.name, 'orukeet')
            self.assertEqual(self.app.entry.cget('state'), 'disabled')
            self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
            self.assertEqual(self.app.device_combo.cget('state'), 'disabled')
            self.assertEqual(self.app.settings_button.cget('state'), 'disabled')
            self.assertEqual(self.app.transcribe_btn.cget('text'), 'Cancel')
            self.assertEqual(self.app.transcribe_btn.cget('state'), 'normal')
            self.assertEqual(self.app.record_button.cget('state'), 'disabled')
            self.assertEqual(self.app.open_btn.cget('state'), 'disabled')
            self.app._record_action()
            self.assertEqual(self.app._mic_state, 'idle', 'Record cannot start while Batch runs')

            self.app._on_transcribe()
            self.assertTrue(self.app.cancel_event.is_set())
            self.app._mic_controls()
            self.assertEqual(self.app.transcribe_btn.cget('state'), 'disabled')
            release.set()
            self._wait_for_batch_idle()

        load_model.assert_called_once()
        transcribe_file.assert_called_once()
        self.assertTrue(model.closed)
        self.assertEqual(self.app.transcribe_btn.cget('text'), 'Transcribe')
        self.assertEqual(self.app.transcribe_btn.cget('state'), 'normal')
        self.assertEqual(self.app.record_button.cget('state'), 'normal')
        self.assertEqual(self.app.track_combo.cget('state'), 'normal')
        self.assertTrue(self.app.status_var.get().startswith('Cancelled'))

    def test_worker_receives_manual_fallback_and_explicit_auto(self):
        folder = Path(self.tmp.name) / 'unprobed-media'
        folder.mkdir()
        (folder / 'movie.mkv').touch()
        self.app.folder_var.set(str(folder))
        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=None), \
             patch.object(transcribe_gui, 'check_bootstrap', return_value=(True, '')):
            self.app._on_folder_change()
            for ordinal in (2, None):
                with self.subTest(ordinal=ordinal):
                    self._select_track(self.app, ordinal)
                    self.app._on_folder_change()
                    with patch.object(transcribe_gui.threading, 'Thread') as thread:
                        self.app._on_transcribe()
                    self.assertEqual(thread.call_args.kwargs['args'][3], ordinal)
                    self.app.worker = None
                    self.app._set_batch_controls(False)

    def test_worker_error_keeps_batch_result_visible_and_unlocks_inputs(self):
        folder = Path(self.tmp.name) / 'error-media'
        folder.mkdir()
        (folder / 'clip.wav').touch()
        self.app.folder_var.set(str(folder))
        self.app._on_folder_change()
        self.app.model_var.set('orukeet')
        with patch.object(transcribe_gui, 'check_bootstrap', return_value=(True, '')), \
             patch.object(transcribe_gui, 'ensure_ffmpeg', return_value=True), \
             patch.object(transcribe_wav, 'load_model', side_effect=OSError('Fake setup failure')):
            self.app._on_transcribe()
            self._wait_for_batch_idle()

        self.assertEqual(self.app.status_var.get(), 'Finished: 0 transcribed, 0 skipped, 1 failed')
        self.assertEqual(self.app.counter_var.get(), '1 / 1')
        self.assertIn('Fake setup failure', self.app.log.get('1.0', 'end'))
        self.assertEqual(self.app.open_btn.cget('state'), 'normal')
        self.assertEqual(self.app.settings_button.cget('state'), 'normal')
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')

    def test_cohere_combo_mapping_and_worker_snapshot(self):
        self.assertEqual(self.app.model_combo.cget('values'),
                         ['Large-v3', 'Turbo', 'Orukeet', 'Cohere Nano'])
        # Display<->id mapping both ways, and the prompt field gates on native-ness.
        self.app._on_model_pick('Cohere Nano')
        self.assertEqual(self.app.model_var.get(), 'cohere-nano')
        self.assertEqual(self.app.model_display_var.get(), 'Cohere Nano')
        self.assertEqual(self.app.prompt_entry.cget('state'), 'disabled')
        self.app._on_model_pick('Turbo')
        self.assertEqual(self.app.model_var.get(), 'turbo')
        self.assertEqual(self.app.prompt_entry.cget('state'), 'normal')
        self.app._on_model_pick('Orukeet')
        self.assertEqual(self.app.prompt_entry.cget('state'), 'disabled')
        self.app._on_model_pick('Cohere Nano')
        self.assertEqual(self.app.prompt_entry.cget('state'), 'disabled')
        self.app._on_model_pick('Bogus')
        self.assertEqual(self.app.model_var.get(), 'cohere-nano', 'unknown label keeps the current model')

        folder = Path(self.tmp.name) / 'cohere-media'
        folder.mkdir()
        media = folder / 'clip.wav'
        media.touch()
        captured = {}

        class UnstartedThread:
            def __init__(self, target, args, daemon):
                captured['args'] = args

            def start(self):
                pass

            def is_alive(self):
                return False

        self.app.folder_var.set(str(folder))
        self.app._on_folder_change()
        self.app.device_var.set('NVIDIA GPU')
        self.app.prompt_var.set('Ignored by Cohere')
        with patch.object(transcribe_gui, 'check_bootstrap', return_value=(True, '')) as bootstrap, \
             patch.object(transcribe_gui.threading, 'Thread', UnstartedThread):
            self.app._on_transcribe()
        self.assertEqual(captured['args'], ([str(media)], False, 'cohere-nano', None, '', 'cuda'),
                         'worker snapshot: device passthrough and empty prompt for Cohere Nano')
        bootstrap.assert_called_once_with(self.tmp.name, 'cohere-nano')
        self.assertEqual(self.app._settings_store.load()['model'], 'cohere-nano')
        self.app.worker = None
        self.app._set_batch_controls(False)

    def test_device_labels_are_not_orukeet_specific(self):
        # The shared device control now serves both native engines.
        labels = []
        def walk(widget):
            for child in widget.winfo_children():
                if hasattr(child, 'cget'):
                    try:
                        labels.append(child.cget('text'))
                    except Exception:
                        pass
                walk(child)
        walk(self.app)
        self.assertIn('Device', labels)
        self.assertNotIn('Orukeet device', labels)
        self.assertTrue(any('Used by Orukeet/Cohere and Record' in str(text) for text in labels), labels)


if __name__ == '__main__':
    unittest.main()
