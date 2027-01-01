"""GUI lifecycle integration using fake recording and inference, no real microphone."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mic_capture
import record_ui
import transcribe_gui
import transcribe_wav
import app_storage
import ui_theme


class FakeCapture:
    duration = 1.0
    level = 0.0
    result = None
    automatic = False
    def __init__(self, identity=None, callback=None):
        self.identity = identity
        self.callback = callback
    def start(self):
        return self
    def request_stop(self):
        fd, path = tempfile.mkstemp(suffix='.wav')
        os.close(fd)
        self.result = mic_capture.CaptureResult(path, 1.0, None, self.automatic, False)
        self.callback(self.result)
    def request_discard(self):
        self.result = mic_capture.CaptureResult(None, 0, None, False, True)
        self.callback(self.result)


class FakeModel:
    def __init__(self, text):
        self.text = text
        self.closed = False
    def transcribe(self, path, progress_callback=None):
        assert os.path.exists(path)
        return [{'text': self.text}]
    def close(self):
        self.closed = True


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app_dir = patch.object(transcribe_gui, 'SCRIPT_DIR', self.tmp.name)
        self.app_dir.start()
        self.capture = patch.object(mic_capture, 'MicrophoneCapture', FakeCapture)
        self.capture.start()
        self.app = transcribe_gui.App()
        self.app.withdraw()
        self.app.update()

    def tearDown(self):
        for timer in self.app.tk.call('after', 'info'):
            self.app.tk.call('after', 'cancel', timer)
        self.app.destroy()
        self.capture.stop()
        self.app_dir.stop()
        self.tmp.cleanup()

    def wait(self, state):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            self.app.update()
            if self.app._mic_state == state:
                return
            time.sleep(.01)
        self.fail(f'Expected {state}; got {self.app._mic_state}')

    def test_success_and_no_speech(self):
        model = FakeModel('  Hello ä  ')
        self.app.model_var.set('orukeet')
        with patch.object(transcribe_wav, 'load_model', return_value=(model, 'orukeet')), \
             patch.object(self.app, '_set_mic_status', wraps=self.app._set_mic_status) as status:
            self.app._record_action()
            self.assertEqual(self.app._mic_state, 'recording')
            self.app._record_action()
            self.wait('idle')
        self.assertFalse([call.args[0] for call in status.call_args_list if 'recording limit' in call.args[0]],
                         'a manual stop must not claim the recording limit')
        self.assertTrue(model.closed)
        self.assertEqual(self.app._mic_entry.text, 'Hello ä')
        self.assertIsNone(self.app._mic_path)
        self.assertEqual(len(self.app._get_history().list()), 1)
        with patch.object(transcribe_wav, 'load_model', return_value=(FakeModel('  '), 'orukeet')):
            self.app.model_var.set('orukeet')
            self.app._record_action()
            self.app._record_action()
            self.wait('idle')
        self.assertEqual(len(self.app._get_history().list()), 1)
        self.assertIn('No speech', self.app.mic_status.cget('text'))

    def test_automatic_limit_status(self):
        model = FakeModel('limit')
        minutes = mic_capture.MAX_DURATION_SECONDS // 60
        self.app.model_var.set('orukeet')
        with patch.object(FakeCapture, 'automatic', True), \
             patch.object(transcribe_wav, 'load_model', return_value=(model, 'orukeet')), \
             patch.object(self.app, '_set_mic_status', wraps=self.app._set_mic_status) as status:
            self.app._record_action()
            self.app._record_action()
            self.wait('idle')
        messages = [call.args[0] for call in status.call_args_list]
        self.assertIn(f'Reached the {minutes}-minute recording limit; transcribing…', messages)
        self.assertFalse([m for m in messages if 'Preparing Orukeet' in m],
                         'an automatic stop must not show the manual-stop status')
        self.assertEqual(self.app.mic_timer.cget('text'), '00:01')
        self.assertEqual(self.app._mic_entry.text, 'limit')
        self.assertEqual(len(self.app._get_history().list()), 1)

    def test_failure_retry_and_save_retry(self):
        self.app.model_var.set('orukeet')
        with patch.object(transcribe_wav, 'load_model', side_effect=RuntimeError('offline')):
            self.app._record_action()
            self.app._record_action()
            self.wait('failed')
        path = self.app._mic_path
        self.assertTrue(os.path.isfile(path))
        with patch.object(transcribe_wav, 'load_model', return_value=(FakeModel('retry'), 'orukeet')), \
             patch.object(app_storage.HistoryStore, 'save', side_effect=app_storage.StorageError('readonly')), \
             patch.object(self.app, '_set_mic_status', wraps=self.app._set_mic_status) as status:
            self.app._retry_mic()
            self.wait('unsaved')
        self.assertFalse([call.args[0] for call in status.call_args_list if 'recording limit' in call.args[0]],
                         'a retry of a manual stop must not claim the recording limit')
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.app._mic_entry.text, 'retry')
        self.assertEqual(self.app.transcribe_btn.cget('state'), 'normal')
        self.app._batch_running = True
        self.app._retry_mic()
        self.assertEqual(self.app._mic_state, 'unsaved')
        self.app._batch_running = False
        self.app._retry_mic()
        self.wait('idle')
        self.assertEqual(len(self.app._get_history().list()), 1)

    def test_track_reset_and_mutual_exclusion(self):
        first = Path(self.tmp.name) / 'first'
        second = Path(self.tmp.name) / 'second'
        first.mkdir()
        second.mkdir()
        (first / 'video.mp4').touch()
        (second / 'video.mp4').touch()
        tracks = [{'index': i, 'codec': 'aac'} for i in range(4)]
        with patch.object(transcribe_wav, 'probe_audio_streams', return_value=tracks):
            self.app.folder_var.set(str(first))
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 3)
            self.app.track_var.set(self.app._track_choices[1][0])
            self.app._track_selected = True
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 0)
            self.app.folder_var.set(str(second))
            self.app._on_folder_change()
            self.assertEqual(self.app._current_track_ordinal(), 3)
        self.app._batch_running = True
        self.app._record_action()
        self.assertEqual(self.app._mic_state, 'idle')
        self.app._batch_running = False
        self.app._record_action()
        self.assertEqual(self.app.transcribe_btn.cget('state'), 'disabled')
        self.assertEqual(self.app.entry.cget('state'), 'disabled')
        self.assertEqual(self.app.track_combo.cget('state'), 'disabled')
        self.assertEqual(self.app.settings_button.cget('state'), 'disabled')
        self.assertEqual(self.app.record_button.cget('text'), 'Stop & Transcribe')
        self.assertEqual(self.app.record_button.cget('state'), 'normal')
        self.app._discard_mic()
        self.wait('idle')
        self.assertEqual(self.app.track_combo.cget('state'), 'normal')

    def test_mic_level_meter_and_silence_hint(self):
        self.addCleanup(setattr, FakeCapture, 'level', 0.0)
        with patch.object(record_ui, 'SILENCE_HINT_SECONDS', 0):
            self.app._record_action()
            self.assertEqual(self.app._mic_state, 'recording')
            self.app._poll_record_queue()
            self.assertEqual(self.app.mic_level.get(), 0.0)
            self.assertIn('no signal', self.app.mic_status.cget('text'))
            self.assertEqual(self.app.mic_level.cget('progress_color'), ui_theme.Theme.BG_ENTRY)

            FakeCapture.level = 0.521
            self.app._poll_record_queue()
            self.assertAlmostEqual(self.app.mic_level.get(), 0.521, places=3)
            self.assertEqual(self.app.mic_level.cget('progress_color'), ui_theme.Theme.GREEN)
            self.assertEqual(self.app.mic_status.cget('text'), 'Recording…')

            FakeCapture.level = 0.98
            self.app._poll_record_queue()
            self.assertAlmostEqual(self.app.mic_level.get(), 0.98, places=3)
            self.assertEqual(self.app.mic_level.cget('progress_color'), ui_theme.Theme.RED)
            FakeCapture.level = 0.0
        self.app.model_var.set('orukeet')
        with patch.object(transcribe_wav, 'load_model', return_value=(FakeModel('level'), 'orukeet')):
            self.app._record_action()
            self.assertEqual(self.app.mic_level.get(), 0.0)
            self.wait('idle')
        self.assertEqual(self.app.mic_level.get(), 0.0)

    def test_settings_cancel_and_save(self):
        settings_path = Path(self.tmp.name) / 'app-data' / 'settings.json'
        self.assertFalse(settings_path.exists(), 'startup hydration must not write defaults')
        mic_a = mic_capture.InputDevice('Test API', 'Microphone A', 1, 48000, True)
        mic_b = mic_capture.InputDevice('Test API', 'Microphone B', 1, 48000, False)
        identity_b = json.dumps(['Test API', 'Microphone B'], ensure_ascii=False)
        with patch.object(mic_capture, 'list_input_devices', return_value=[mic_a, mic_b]):
            self.app._open_settings()
        self.assertEqual(set(self.app._settings_vars), {'input_device'})
        choice_b = next(label for label, identity in self.app._input_choices.items() if identity == identity_b)
        self.app._settings_vars['input_device'].set(choice_b)
        self.app._close_settings()
        self.assertEqual(self.app._mic_input, 'default')
        self.assertFalse(settings_path.exists(), 'Cancel must discard the microphone draft')

        # Batch choices persist immediately and preserve the committed mic identity.
        identity_a = json.dumps(['Test API', 'Microphone A'], ensure_ascii=False)
        self.app._mic_input = identity_a
        self.app.model_var.set('turbo')
        self.app.device_var.set('CPU')
        self.app.vtt_var.set(True)
        self.app.prompt_var.set('Finnish meeting')
        self.assertTrue(self.app._flush_prompt_settings())
        saved = app_storage.SettingsStore(settings_path).load()
        self.assertEqual(saved, {
            'model': 'turbo', 'device': 'cpu', 'prompt': 'Finnish meeting',
            'vtt': True, 'input_device': identity_a,
        })

        # A successful mic Save updates only the committed identity and keeps
        # the current Batch preferences. Record consumes that committed identity.
        with patch.object(mic_capture, 'list_input_devices', return_value=[mic_a, mic_b]):
            self.app._open_settings()
        choice_b = next(label for label, identity in self.app._input_choices.items() if identity == identity_b)
        self.app._settings_vars['input_device'].set(choice_b)
        self.app._save_microphone_settings()
        self.assertIsNone(self.app.settings_window)
        self.assertEqual(self.app._mic_input, identity_b)
        saved = app_storage.SettingsStore(settings_path).load()
        self.assertEqual(saved['input_device'], identity_b)
        self.assertEqual((saved['model'], saved['device'], saved['prompt'], saved['vtt']),
                         ('turbo', 'cpu', 'Finnish meeting', True))
        self.app._record_action()
        self.assertEqual(self.app._capture.identity, ('Test API', 'Microphone B'))
        self.app._discard_mic()
        self.wait('idle')

    def test_microphone_save_failure_does_not_commit_draft(self):
        settings_path = Path(self.tmp.name) / 'app-data' / 'settings.json'
        mic = mic_capture.InputDevice('Test API', 'Microphone B', 1, 48000, True)
        identity = json.dumps(['Test API', 'Microphone B'], ensure_ascii=False)
        with patch.object(mic_capture, 'list_input_devices', return_value=[mic]):
            self.app._open_settings()
        choice = next(label for label, value in self.app._input_choices.items() if value == identity)
        self.app._settings_vars['input_device'].set(choice)
        store = self.app._settings_store
        real_save = store.save
        attempts = []

        def fail_once(settings):
            attempts.append(dict(settings))
            if len(attempts) == 1:
                raise app_storage.StorageError('read-only settings file')
            return real_save(settings)

        with patch.object(store, 'save', side_effect=fail_once):
            self.app._save_microphone_settings()
            self.assertIsNotNone(self.app.settings_window)
            self.assertEqual(self.app._mic_input, 'default')
            self.assertIn("couldn’t be saved", self.app.settings_save_status.cget('text'))
            self.assertEqual(store.load()['input_device'], 'default')
            self.app._save_microphone_settings()

        self.assertIsNone(self.app.settings_window)
        self.assertEqual(self.app._mic_input, identity)
        self.assertEqual(store.load()['input_device'], identity)
        self.assertEqual(len(attempts), 2)

    def test_record_labels_follow_batch_model(self):
        def texts(widget):
            found = []
            for child in widget.winfo_children():
                if hasattr(child, 'cget'):
                    try:
                        found.append(str(child.cget('text')))
                    except Exception:
                        pass
                found.extend(texts(child))
            return found
        self.assertEqual(self.app.mic_status.cget('text'), 'Ready. First model setup may need internet.')
        labels = texts(self.app.record_tab)
        self.assertIn('Recording uses the Batch model and device.', labels)
        self.assertFalse([t for t in labels if 'Orukeet' in t or 'Orokeet' in t], labels)

    def test_record_uses_selected_native_model_and_device(self):
        self.app.model_var.set('cohere-nano')
        self.app.device_var.set('CPU')
        model = FakeModel('cohere take')
        with patch.object(transcribe_wav, 'load_model', return_value=(model, 'cohere-nano')) as load, \
             patch.object(transcribe_wav, 'transcribe_audio_segments') as helper, \
             patch.object(self.app, '_set_mic_status', wraps=self.app._set_mic_status) as status:
            self.app._record_action()
            self.app._record_action()
            self.wait('idle')
        self.assertEqual(load.call_args.args[0], 'cohere-nano', 'Record must load the Batch-selected model')
        self.assertEqual(load.call_args.kwargs.get('device'), 'cpu', 'Batch device maps through')
        helper.assert_not_called()
        self.assertTrue(model.closed)
        self.assertEqual(self.app._mic_entry.text, 'cohere take')
        self.assertIn('Preparing Cohere Nano; first run may need internet…',
                      [call.args[0] for call in status.call_args_list])

    def test_record_whisper_goes_through_shared_helper(self):
        self.app.model_var.set('turbo')
        self.app.device_var.set('NVIDIA GPU')  # ignored by Whisper
        self.app.prompt_var.set('Council meeting')
        whisper = object()
        captured = {}

        def fake_helper(model, compute_used, path, **kwargs):
            captured['compute'] = compute_used
            captured['path'] = path
            captured['kwargs'] = kwargs
            return [{'start': 0.0, 'end': 1.0, 'text': 'Hello council.'}]

        with patch.object(transcribe_wav, 'load_model', return_value=(whisper, 'cuda')) as load, \
             patch.object(transcribe_wav, 'transcribe_audio_segments', side_effect=fake_helper) as helper, \
             patch.object(self.app, '_set_mic_status', wraps=self.app._set_mic_status) as status:
            self.app._record_action()
            self.app._record_action()
            self.wait('idle')
        load.assert_called_once_with('turbo', 'auto')
        helper.assert_called_once()
        self.assertEqual(captured['compute'], 'cuda')
        prompt = captured['kwargs']['prompt']
        self.assertTrue(prompt.startswith('This is a scripted voiceover'), prompt)
        self.assertIn('Council meeting', prompt)
        self.assertTrue(callable(captured['kwargs']['progress_callback']))
        self.assertEqual(self.app._mic_entry.text, 'Hello council.')
        self.assertIn('Preparing Turbo; first run may need internet…',
                      [call.args[0] for call in status.call_args_list])


if __name__ == '__main__':
    unittest.main()
