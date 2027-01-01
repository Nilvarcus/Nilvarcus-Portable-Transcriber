r"""Plain-assert integration tests; run with .venv\Scripts\python.exe tests\test_orukeet_engine.py.

No model downloads, inference, or real audio decoding are performed.
"""
import os
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transcribe_wav as engine


class FakeBackend:
    instances = []
    segments = []

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self.calls = []
        self.instances.append(self)

    def transcribe(self, path, progress_callback=None):
        self.calls.append((path, progress_callback))
        return list(self.segments)

    def close(self):
        pass


def test_load_model():
    status = lambda *args: None
    fake_module = types.ModuleType("orukeet_backend")
    fake_module.OrukeetBackend = FakeBackend
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"orukeet_backend": fake_module}):
        model, compute = engine.load_model("orukeet", "auto", device="cpu", app_dir=directory, setup_status=status)
        assert isinstance(model, FakeBackend), type(model)
        # Verify all integration options reach the backend, regardless of positional/keyword form.
        values = list(model.args) + list(model.kwargs.values())
        assert "cpu" in values, (model.args, model.kwargs)
        assert directory in values, (model.args, model.kwargs)
        assert status in values, (model.args, model.kwargs)
        assert compute is not None


def test_outputs_and_silence():
    fake_module = types.ModuleType("orukeet_backend")
    fake_module.OrukeetBackend = FakeBackend
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"orukeet_backend": fake_module}):
        wav = os.path.join(directory, "clip.wav")
        Path(wav).touch()
        model = FakeBackend()
        # This phrase is removed by Whisper's hallucination filter; Orukeet must preserve it.
        model.segments = [{"start": 0.0, "end": 1.25, "text": "Thank you."}]
        progress = lambda *args: None
        with patch.object(engine, "get_duration", return_value=2.0):
            ok = engine.transcribe_file(wav, model, "orukeet", prompt="ignored", terms="ignored", write_vtt_flag=True, progress_callback=progress)
        assert ok, "Orukeet transcription failed"
        assert len(model.calls) == 1 and model.calls[0][0] == wav, model.calls
        assert callable(model.calls[0][1]), model.calls
        txt = Path(directory, "clip.txt").read_text(encoding="utf-8")
        vtt = Path(directory, "clip.vtt").read_text(encoding="utf-8")
        assert txt.strip() == "Thank you.", txt
        assert "WEBVTT" in vtt and "Thank you." in vtt, vtt
        assert "00:00:00.000 --> 00:00:01.250" in vtt, vtt

        model.segments = []
        with patch.object(engine, "get_duration", return_value=2.0):
            ok = engine.transcribe_file(wav, model, "orukeet", write_vtt_flag=True)
        assert ok, "Silent Orukeet audio should succeed"
        assert Path(directory, "clip.txt").read_text(encoding="utf-8") == ""
        assert Path(directory, "clip.vtt").read_text(encoding="utf-8").strip() == "WEBVTT"


def test_cli_forwarding_and_skip():
    with tempfile.TemporaryDirectory() as directory:
        wav = os.path.join(directory, "clip.wav")
        Path(wav).touch()
        model = FakeBackend()
        args = ["transcribe_wav.py", wav, "--model", "orukeet", "--device", "cpu", "--vtt"]
        with patch.object(sys, "argv", args), patch.object(engine, "load_model", return_value=(model, "orukeet")) as load, patch.object(engine, "transcribe_file", return_value=True) as transcribe:
            engine.main()
        assert load.call_count == 1
        assert load.call_args.args[:2] == ("orukeet", "auto"), load.call_args
        assert load.call_args.kwargs.get("device") == "cpu", load.call_args
        assert transcribe.call_count == 1
        assert transcribe.call_args.args[:3] == (wav, model, "orukeet"), transcribe.call_args
        assert transcribe.call_args.kwargs.get("write_vtt_flag") is True

        Path(directory, "clip.txt").write_text("already done", encoding="utf-8")
        with patch.object(sys, "argv", args), patch.object(engine, "load_model") as load, patch.object(engine, "transcribe_file") as transcribe:
            engine.main()
        assert not load.called and not transcribe.called, (load.call_args, transcribe.call_args)
        assert Path(directory, "clip.txt").read_text(encoding="utf-8") == "already done"


def main():
    test_load_model()
    test_outputs_and_silence()
    test_cli_forwarding_and_skip()
    print("All Orukeet integration tests passed.")


if __name__ == "__main__":
    main()
