"""Plain-assert tests for the GUI QueueWriter (no pytest needed).

Run:  .venv\\Scripts\\python.exe tests\\test_queue_writer.py

QueueWriter sits under redirect_stdout/stderr around transcribe_file:
complete lines are enqueued to the GUI queue the moment they arrive (live
log) and recorded in .lines for post-hoc error scanning. Covers mid-line
chunk splitting, flush of the trailing partial line, whitespace-line
filtering, and tqdm-style carriage-return overwrites.
"""
import os
import queue
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import transcribe_gui  # import is side-effect-safe; no window is opened


def drain(q):
    items = []
    try:
        while True:
            items.append(q.get_nowait())
    except queue.Empty:
        return items


def main():
    # 1. mid-line chunk: only complete lines are enqueued
    q = queue.Queue()
    w = transcribe_gui.QueueWriter(q)
    n = w.write("Transcribing: a.wav\n")
    assert n == len("Transcribing: a.wav\n"), n
    assert drain(q) == [("log", "Transcribing: a.wav")], drain(q)
    w.write("  Prompt: 'x'\n")
    assert drain(q) == [("log", "  Prompt: 'x'")]

    # 2. several lines in one write
    w.write("a\nb\nc\n")
    assert drain(q) == [("log", "a"), ("log", "b"), ("log", "c")]

    # 3. trailing partial line is held until flushed
    w.write("partial")
    assert drain(q) == []
    w.flush()
    assert drain(q) == [("log", "partial")]
    w.flush()   # second flush is a no-op
    assert drain(q) == []

    # 4. pure-whitespace lines are dropped
    w.write("\n \n\n")
    assert drain(q) == []

    # 5. tqdm-style carriage-return overwrites keep the final state only
    w.write("40%\r50%\r60%\n")
    assert drain(q) == [("log", "60%")]

    # 6. plain CRLF endings keep their content
    w.write("Progress: 50%\r\n")
    assert drain(q) == [("log", "Progress: 50%")]

    # 7. recorded .lines matches queued log lines (for FAILED error scanning)
    q2 = queue.Queue()
    lines = []
    w2 = transcribe_gui.QueueWriter(q2, lines)
    w2.write("ERROR: No segments produced.\n")
    w2.write("WARNING: style collapsed\n")
    w2.flush()
    assert lines == ["ERROR: No segments produced.", "WARNING: style collapsed"], lines
    assert [p for _, p in drain(q2)] == lines

    # 8. empty write is a no-op returning 0
    assert transcribe_gui.QueueWriter(queue.Queue()).write("") == 0

    print("All QueueWriter tests passed.")


if __name__ == "__main__":
    main()