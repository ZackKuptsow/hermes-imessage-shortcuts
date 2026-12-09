"""The sanitize stage: what a `/s` text loses before the grammar reads it (the design note's stage 2).

Every control character but a newline, every format character (zero-width characters,
bidirectional controls, tag characters, the byte-order mark) and the variation-selector
supplement are stripped, not refused. The words answer a text may send is capped after that.
"""

from __future__ import annotations

import unittest

from support import plugin_module

session_sanitize = plugin_module("session_sanitize")

# One of each kind the stage strips, built from its code point when the tests run: an escape in
# a string literal would put the character itself in the compiled file, which the scan of the
# clone refuses (tests/test_no_hidden_characters_compiled.py).
STRIPPED = {label: chr(code_point) for label, code_point in {
    "a tab": 0x09, "a carriage return": 0x0D, "an escape": 0x1B, "a delete": 0x7F, "a C1 control": 0x85,
    "a zero-width space": 0x200B, "a zero-width joiner": 0x200D, "a soft hyphen": 0xAD,
    "a left-to-right mark": 0x200E, "a right-to-left override": 0x202E, "a bidirectional isolate": 0x2066,
    "a byte-order mark": 0xFEFF, "a word joiner": 0x2060, "a tag character": 0xE0041,
    "the cancel tag": 0xE007F, "a variation selector supplement character": 0xE0100,
    "the last variation selector supplement character": 0xE01EF,
}.items()}


class SanitizeTest(unittest.TestCase):
    def test_each_hidden_character_is_stripped_wherever_it_sits(self):
        for label, character in STRIPPED.items():
            with self.subTest(label):
                self.assertEqual(session_sanitize.sanitize_session_text(f"{character}/s 1{character} yes{character}"),
                                 "/s 1 yes")

    def test_a_newline_and_the_words_he_typed_are_kept(self):
        text = "/s 3 Use main,\nthen run the tests. Café, naïve, 日本語, 1 + 2 = 3?"
        self.assertEqual(session_sanitize.sanitize_session_text(text), text)

    def test_an_emoji_with_its_own_variation_selector_is_kept(self):
        # U+FE0F is a variation selector outside the supplement: it shapes an emoji, so it stays.
        self.assertEqual(session_sanitize.sanitize_session_text("/s 3 ok \u2764\ufe0f"), "/s 3 ok \u2764\ufe0f")

    def test_the_cap_on_a_words_answer_is_one_thousand_characters(self):
        self.assertEqual(session_sanitize.MAXIMUM_ANSWER_CHARACTERS, 1000)


if __name__ == "__main__":
    unittest.main()
