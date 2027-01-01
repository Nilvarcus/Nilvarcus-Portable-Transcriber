"""Plain-assert tests for compose_prompt() (no pytest needed).

Run:  .venv\\Scripts\\python.exe tests\\test_prompt_compose.py

Covers the shared prompt composition in transcribe_wav.py:
  DEFAULT_PROMPT is the content-neutral style anchor (no domain bias),
  user hints are appended to it (or used bare when use_anchor=False),
  keyword-list and over-length hints produce warnings, and the cleaned
  hint is returned separately so style-collapse retry can reuse it.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import transcribe_wav


def main():
    D = transcribe_wav.DEFAULT_PROMPT

    # 0. the anchor itself is content-neutral (regression on the old default)
    assert "gameplay" not in D.lower(), D
    assert "capitalization" in D and "punctuation" in D, D

    # 1. default (no hint) -> anchor only
    prompt, clean, warns = transcribe_wav.compose_prompt(None)
    assert prompt == D and clean is None and warns == [], (prompt, clean, warns)

    # 2. anchor + hint -> combined, starts with the anchor, hint preserved
    hint = "Podcast interview, two hosts."
    prompt, clean, warns = transcribe_wav.compose_prompt(hint)
    assert prompt == f"{D} {hint}", prompt
    assert prompt.startswith(D), prompt
    assert clean == hint, clean
    assert warns == [], warns

    # 3. whitespace-only hint -> default path
    prompt, clean, warns = transcribe_wav.compose_prompt("   \t ")
    assert prompt == D and clean is None and warns == [], (prompt, clean, warns)

    # 4. use_anchor=False -> bare hint, not anchored
    hint2 = "Documentary narration about deep-sea exploration."
    prompt, clean, warns = transcribe_wav.compose_prompt(hint2, use_anchor=False)
    assert prompt == hint2 and clean == hint2 and warns == [], (prompt, clean, warns)
    assert not prompt.startswith(D), prompt

    # 4b. use_anchor=False + no hint -> no prompt at all (CLI --no-default-prompt)
    prompt, clean, warns = transcribe_wav.compose_prompt(None, use_anchor=False)
    assert prompt is None and clean is None and warns == [], (prompt, clean, warns)

    # 5. keyword-list hint (commas, no sentence punctuation) -> warned, still used
    prompt, clean, warns = transcribe_wav.compose_prompt("BossName, Item")
    assert prompt == f"{D} BossName, Item", prompt
    assert any("keyword list" in w for w in warns), warns
    assert clean == "BossName, Item", clean

    # 5b. sentence with a comma is NOT a keyword list (sentence punctuation wins)
    prompt, clean, warns = transcribe_wav.compose_prompt("Podcast interview, two hosts.")
    assert warns == [], warns

    # 6. very long composed prompt -> length warning
    long_hint = "x" * 650   # no punctuation/commas -> only the length warning fires
    prompt, clean, warns = transcribe_wav.compose_prompt(long_hint)
    assert len(prompt) > 600, len(prompt)
    assert any("224" in w for w in warns), warns
    assert clean == long_hint, clean

    # 7. style-retry premise holds: anchored prompts start with the anchor,
    #    which transcribe_file's collapse-retry and warning path rely on.
    prompt, clean, warns = transcribe_wav.compose_prompt("Lecture about Roman history.")
    assert prompt.startswith(transcribe_wav.DEFAULT_PROMPT), prompt

    print("All compose_prompt tests passed.")


if __name__ == "__main__":
    main()