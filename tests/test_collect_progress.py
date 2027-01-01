"""Plain-assert tests for _collect_segments() progress reporting (no pytest).

Run:  .venv\\Scripts\\python.exe tests\\test_collect_progress.py

Covers the incremental progress hook in transcribe_wav.py:
  on_progress(max_end) is called per segment with a monotone, total-clamped
  position; the (done, total) partial-lambda shape transcribe_file builds;
  no-op behavior without a callback or with a zero/unknown duration; and the
  plain dict collection the transcription pipeline depends on.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import transcribe_wav


def seg(start, end, text="hello world"):
    return SimpleNamespace(start=start, end=end, text=text, avg_logprob=-0.5, no_speech_prob=0.1)


def main():
    # 1. no callback -> plain dict collection (regression vs old comprehension)
    segs = [seg(0.0, 1.5, "one"), seg(1.5, 3.0, "two")]
    out = transcribe_wav._collect_segments(iter(segs))
    assert out == [
        {"start": 0.0, "end": 1.5, "text": "one", "avg_logprob": -0.5, "no_speech_prob": 0.1},
        {"start": 1.5, "end": 3.0, "text": "two", "avg_logprob": -0.5, "no_speech_prob": 0.1},
    ], out

    # 2. monotone clamping: a regressed end must not move progress backwards
    seen = []
    transcribe_wav._collect_segments(iter([seg(0.0, 1.0), seg(1.0, 0.5), seg(1.0, 2.0)]),
                                     on_progress=seen.append, total_duration=4.0)
    assert seen == [1.0, 1.0, 2.0], seen

    # 3. progress never exceeds the total duration
    seen = []
    transcribe_wav._collect_segments(iter([seg(0.0, 5.0), seg(5.0, 7.0)]),
                                     on_progress=seen.append, total_duration=4.0)
    assert seen == [4.0, 4.0], seen

    # 4. transcribe_file's partial-duration lambda shape: cb(done, total)
    got = []
    total_duration = 4.0
    if True:
        def report(done_seconds, _total=total_duration):
            got.append((done_seconds, _total))
    transcribe_wav._collect_segments(iter([seg(0.0, 1.0), seg(1.0, 3.9)]),
                                     on_progress=report, total_duration=total_duration)
    assert got == [(1.0, 4.0), (3.9, 4.0)], got

    # 5. zero/unknown duration -> callback is never called
    seen = []
    transcribe_wav._collect_segments(iter([seg(0.0, 1.0)]),
                                     on_progress=seen.append, total_duration=0)
    assert seen == [], seen
    seen = []
    transcribe_wav._collect_segments(iter([seg(0.0, 1.0)]),
                                     on_progress=seen.append, total_duration=None)
    assert seen == [], seen

    # 6. empty generator -> empty list, no calls
    seen = []
    out = transcribe_wav._collect_segments(iter([]), on_progress=seen.append, total_duration=4.0)
    assert out == [] and seen == [], (out, seen)

    print("All _collect_segments progress tests passed.")


if __name__ == "__main__":
    main()