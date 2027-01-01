r"""Plain-assert integration tests for the Cohere Nano engine paths.
Run with .venv\Scripts\python.exe tests\test_cohere_engine.py

No model downloads, inference, or real audio decoding are performed.
"""
import contextlib
import io
import os
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transcribe_wav as engine


class FakeBackend:
    instances = []
    segments = []

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self.calls = []
        self.closed = False
        self.instances.append(self)

    def transcribe(self, path, progress_callback=None):
        self.calls.append((path, progress_callback))
        return list(self.segments)

    def close(self):
        self.closed = True


def cohere_module():
    fake = types.ModuleType("cohere_backend")
    fake.CohereBackend = FakeBackend
    return fake


def seg(start, end, text):
    return SimpleNamespace(start=start, end=end, text=text, avg_logprob=-0.5, no_speech_prob=0.1)


def test_load_model():
    status = lambda *args: None
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"cohere_backend": cohere_module()}):
        model, compute = engine.load_model("cohere-nano", "auto", device="cuda", app_dir=directory, setup_status=status)
        assert isinstance(model, FakeBackend), type(model)
        assert compute == "cohere-nano", compute
        values = list(model.args) + list(model.kwargs.values())
        assert "cuda" in values, (model.args, model.kwargs)
        assert directory in values, (model.args, model.kwargs)
        assert status in values, (model.args, model.kwargs)
    try:
        engine.load_model("cohere-nano", "int8")
    except ValueError as e:
        assert "--compute" in str(e), e
    else:
        raise AssertionError("compute type accepted for Cohere Nano")
    # Whisper still rejects the native device flag.
    try:
        engine.load_model("turbo", "auto", device="cpu")
    except ValueError as e:
        assert "--device" in str(e), e
    else:
        raise AssertionError("device accepted for Whisper")
    # And Orukeet keeps its own message.
    try:
        engine.load_model("orukeet", "float16")
    except ValueError as e:
        assert "Orukeet" in str(e), e
    else:
        raise AssertionError("compute type accepted for Orukeet")


def test_outputs_and_silence():
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"cohere_backend": cohere_module()}):
        wav = os.path.join(directory, "clip.wav")
        Path(wav).touch()
        model = FakeBackend()
        # This phrase is removed by Whisper's hallucination filter; Cohere must preserve it.
        model.segments = [{"start": 0.0, "end": 1.25, "text": "Thank you."}]
        progress = lambda *args: None
        with patch.object(engine, "get_duration", return_value=2.0):
            ok = engine.transcribe_file(wav, model, "cohere-nano", prompt="ignored", terms="ignored", write_vtt_flag=True, progress_callback=progress)
        assert ok, "Cohere transcription failed"
        assert len(model.calls) == 1 and model.calls[0][0] == wav, model.calls
        assert callable(model.calls[0][1]), model.calls
        txt = Path(directory, "clip.txt").read_text(encoding="utf-8")
        vtt = Path(directory, "clip.vtt").read_text(encoding="utf-8")
        assert txt.strip() == "Thank you.", txt
        assert "WEBVTT" in vtt and "Thank you." in vtt, vtt
        assert "00:00:00.000 --> 00:00:01.250" in vtt, vtt

        model.segments = []
        with patch.object(engine, "get_duration", return_value=2.0):
            ok = engine.transcribe_file(wav, model, "cohere-nano", write_vtt_flag=True)
        assert ok, "Silent Cohere audio should succeed"
        assert Path(directory, "clip.txt").read_text(encoding="utf-8") == ""
        assert Path(directory, "clip.vtt").read_text(encoding="utf-8").strip() == "WEBVTT"


def test_cli_forwarding_validation_and_close():
    with tempfile.TemporaryDirectory() as directory:
        wav = os.path.join(directory, "clip.wav")
        Path(wav).touch()
        model = FakeBackend()
        args = ["transcribe_wav.py", wav, "--model", "cohere-nano", "--device", "cuda", "--vtt"]
        with patch.object(sys, "argv", args), patch.object(engine, "load_model", return_value=(model, "cohere-nano")) as load, patch.object(engine, "transcribe_file", return_value=True) as transcribe:
            engine.main()
        assert load.call_count == 1
        assert load.call_args.args[:2] == ("cohere-nano", "auto"), load.call_args
        assert load.call_args.kwargs.get("device") == "cuda", load.call_args
        assert transcribe.call_count == 1
        assert transcribe.call_args.args[:3] == (wav, model, "cohere-nano"), transcribe.call_args
        assert transcribe.call_args.kwargs.get("write_vtt_flag") is True
        assert model.closed, "native model must be closed after the batch"

        Path(directory, "clip.txt").write_text("already done", encoding="utf-8")
        with patch.object(sys, "argv", args), patch.object(engine, "load_model") as load, patch.object(engine, "transcribe_file") as transcribe:
            engine.main()
        assert not load.called and not transcribe.called, (load.call_args, transcribe.call_args)
        assert Path(directory, "clip.txt").read_text(encoding="utf-8") == "already done"
        Path(directory, "clip.txt").unlink()

        for extra in (["--compute", "int8"], ["--prompt", "hint"]):
            bad = args + extra
            if extra[0] == "--prompt":
                # prompt is accepted but ignored with a warning, not an error
                out = io.StringIO()
                with patch.object(sys, "argv", bad), patch.object(engine, "load_model", return_value=(model, "cohere-nano")), \
                     patch.object(engine, "transcribe_file", return_value=True):
                    with contextlib.redirect_stdout(out):
                        engine.main()
                assert "ignored by Cohere Nano" in out.getvalue(), out.getvalue()
                continue
            with patch.object(sys, "argv", bad):
                try:
                    with contextlib.redirect_stderr(io.StringIO()):
                        engine.main()
                except SystemExit as e:
                    assert e.code != 0, e.code
                else:
                    raise AssertionError(f"CLI accepted {extra}")


def test_transcribe_audio_segments_native():
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"cohere_backend": cohere_module()}):
        wav = os.path.join(directory, "take.wav")
        Path(wav).touch()
        model = FakeBackend()
        model.segments = [{"start": 0.0, "end": 1.0, "text": "Hello there."}]
        seen = []
        out = engine.transcribe_audio_segments(model, "cohere-nano", wav,
                                               progress_callback=lambda d, t: seen.append((d, t)))
        assert out == model.segments, out
        assert model.calls and model.calls[0][0] == wav, model.calls
        # The helper calls the backend with only the audio path and progress hook.
        assert len(model.calls[0]) == 2, model.calls


def test_transcribe_audio_segments_whisper():
    class FakeWhisper:
        def __init__(self, segments):
            self.segments = segments
            self.kwargs = None

        def transcribe(self, path, **kwargs):
            self.kwargs = kwargs
            info = SimpleNamespace(duration=5.0)
            return iter(self.segments), info

    model = FakeWhisper([seg(0.0, 2.0, "Hello there."), seg(2.0, 3.0, "Thank you."),
                         seg(3.0, 3.2, "You"), ])
    seen = []
    out = engine.transcribe_audio_segments(model, "cuda", "unused.wav", prompt="anchor",
                                           progress_callback=lambda d, t: seen.append((d, t)))
    assert [s["text"] for s in out] == ["Hello there."], out
    assert model.kwargs["initial_prompt"] == "anchor", model.kwargs
    assert model.kwargs["vad_filter"] is True, model.kwargs
    assert "hotwords" not in model.kwargs, model.kwargs
    assert seen == [(2.0, 5.0), (3.0, 5.0), (3.2, 5.0)], seen

    # No prompt but a user hint: the hint becomes the prompt.
    model2 = FakeWhisper([seg(0.0, 2.0, "Plain words.")])
    out2 = engine.transcribe_audio_segments(model2, "int8", "unused.wav", user_prompt="fallback hint")
    assert model2.kwargs["initial_prompt"] == "fallback hint", model2.kwargs
    assert [s["text"] for s in out2] == ["Plain words."], out2

    # use_vad=False drops the VAD options; progress without a callback is fine.
    model3 = FakeWhisper([seg(0.0, 2.0, "No vad here.")])
    engine.transcribe_audio_segments(model3, "cuda", "unused.wav", prompt="x", use_vad=False)
    assert "vad_filter" not in model3.kwargs, model3.kwargs

    # Duration fallback: info.duration missing -> engine get_duration used.
    class NoDuration(FakeWhisper):
        def transcribe(self, path, **kwargs):
            self.kwargs = kwargs
            return iter(self.segments), SimpleNamespace(duration=0)
    model4 = NoDuration([seg(0.0, 1.0, "Two words here."), seg(1.0, 4.0, "More spoken text.")])
    got = []
    with patch.object(engine, "get_duration", return_value=4.0):
        engine.transcribe_audio_segments(model4, "cuda", "unused.wav", prompt="x",
                                         progress_callback=lambda d, t: got.append((d, t)))
    assert got and all(t == 4.0 for _, t in got), got


def test_native_model_sets_stay_in_sync():
    assert engine.NATIVE_MODELS == {"orukeet", "cohere-nano"}, engine.NATIVE_MODELS
    import transcribe_gui
    assert set(transcribe_gui.NATIVE_MODELS) == engine.NATIVE_MODELS, transcribe_gui.NATIVE_MODELS
    assert transcribe_gui.NATIVE_LABELS == engine.NATIVE_LABELS


def main():
    test_load_model()
    test_outputs_and_silence()
    test_cli_forwarding_validation_and_close()
    test_transcribe_audio_segments_native()
    test_transcribe_audio_segments_whisper()
    test_native_model_sets_stay_in_sync()
    print("All Cohere engine integration tests passed.")


if __name__ == "__main__":
    main()
