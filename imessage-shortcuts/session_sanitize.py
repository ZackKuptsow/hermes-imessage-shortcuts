"""The sanitize stage of a session command: what a `/s` text loses before the grammar reads it.

The design note's stage 2, run after every check on the text has passed and before
`session_grammar` parses it: every control character but a newline, every format character
(zero-width characters, bidirectional controls, tag characters, the byte-order mark) and the
variation-selector supplement are stripped. A renderer hides them and nothing reads them as
words, so none of them may reach a session in an answer, or decide how a text is parsed. They
are stripped rather than the text refused (the note's "Calls this draft made", 1).

A words answer longer than MAXIMUM_ANSWER_CHARACTERS after this is refused whole by
`session_control`, never cut: a cut answer would send something that was not typed.
"""

from __future__ import annotations

import unicodedata

MAXIMUM_ANSWER_CHARACTERS = 1000
KEPT_CONTROL = "\n"
# Unicode's general categories for a control character and a format character.
CONTROL_CATEGORY = "Cc"
FORMAT_CATEGORY = "Cf"
# The variation-selector supplement, U+E0100 to U+E01EF: marks with no glyph of their own.
VARIATION_SELECTOR_SUPPLEMENT = range(0xE0100, 0xE01F0)


def is_hidden(character: str) -> bool:
    """Whether *character* is one the sanitize stage strips."""
    if character == KEPT_CONTROL:
        return False
    if ord(character) in VARIATION_SELECTOR_SUPPLEMENT:
        return True
    return unicodedata.category(character) in (CONTROL_CATEGORY, FORMAT_CATEGORY)


def sanitize_session_text(text: str) -> str:
    """*text* with every hidden character stripped (`is_hidden`), and nothing else changed."""
    return "".join(character for character in text if not is_hidden(character))
