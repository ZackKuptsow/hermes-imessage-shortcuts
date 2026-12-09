"""The closed grammar of a session command: what a text beginning `/s` asks for.

A text is a session command only when its whole first token is `/s`; anything else that
starts with `/s` is help. Nothing in the grammar puts a session or a prompt on the board.
"""

from __future__ import annotations

import unittest

from support import plugin_module

session_grammar = plugin_module("session_grammar")


class FirstTokenTest(unittest.TestCase):
    def test_a_text_whose_first_token_is_slash_s_is_a_session_command(self):
        for text in ("/s", "/S", "  /s  ", "/s 3 yes", "/s stop 2", "/s\n4 the main branch", "/s hello"):
            with self.subTest(text=text):
                self.assertTrue(session_grammar.is_session_command(text))

    def test_a_longer_first_token_or_a_later_slash_s_is_not(self):
        for text in ("/sx", "/status", "/steer go", "/stop", "/s3 yes", "s 3 yes", "", "   ",
                     "hello /s", "/new", "OTIS", "/ s"):
            with self.subTest(text=text):
                self.assertFalse(session_grammar.is_session_command(text))


class ParseTest(unittest.TestCase):
    def parse(self, text: str):
        return session_grammar.parse_session_command(text)

    def test_slash_s_alone_lists(self):
        for text in ("/s", " /S ", "/s\n"):
            with self.subTest(text=text):
                self.assertEqual(self.parse(text), session_grammar.ListSessions())

    def test_a_number_and_words_is_a_reply_to_that_prompt_with_the_words_as_written(self):
        self.assertEqual(self.parse("/s 7 Use the main branch."),
                         session_grammar.PromptReply(number=7, words="Use the main branch."))
        self.assertEqual(self.parse("  /s   12   two   spaces kept  "),
                         session_grammar.PromptReply(number=12, words="two   spaces kept"))

    def test_yes_and_no_are_verdicts_in_any_case_with_a_phones_punctuation(self):
        cases = {"/s 7 yes": "yes", "/s 7 YES": "yes", "/s 7 Yes.": "yes", "/s 7 yes!": "yes",
                 "/s 7 no": "no", "/s 7 No?": "no", "/s 7 no!!": "no"}
        for text, verdict in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.parse(text).verdict, verdict)

    def test_other_words_carry_no_verdict_so_an_approval_cannot_take_them(self):
        for text in ("/s 7 yes please", "/s 7 yess", "/s 7 nope", "/s 7 y", "/s 7 ok", "/s 7 no, run ls instead",
                     "/s 7 yes,"):
            with self.subTest(text=text):
                self.assertIsNone(self.parse(text).verdict)

    def test_a_bare_whole_number_names_a_choice_with_a_phones_punctuation(self):
        cases = {"/s 7 2": 2, "/s 7 1.": 1, "/s 7 3!": 3, "/s 7 02": 2, "/s 7 0": 0, "/s 7 999999": 999999}
        for text, choice in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.parse(text).choice, choice)

    def test_other_words_name_no_choice(self):
        for text in ("/s 7 2 please", "/s 7 two", "/s 7 -1", "/s 7 1.5", "/s 7 ７", "/s 7 ²", "/s 7 1234567",
                     "/s 7 #2", "/s 7 2,3", "/s 7 1 2", "/s 7 yes"):
            with self.subTest(text=text):
                self.assertIsNone(self.parse(text).choice)

    def test_stop_and_a_number_stops_that_session(self):
        for text in ("/s stop 2", "/S STOP 2", "/s Stop 2.", "/s stop 2!"):
            with self.subTest(text=text):
                self.assertEqual(self.parse(text), session_grammar.StopSession(number=2))

    def test_anything_else_beginning_slash_s_is_help(self):
        for text in ("/s hello", "/s 7", "/s stop", "/s stop two", "/s stop 2 now", "/s stop 2 3",
                     "/s -1 yes", "/s 1.5 yes", "/s ７ yes", "/s ² yes", "/s 1234567 yes", "/s stop 1234567",
                     "/s on dotfiles", "/s add 3", "/s help"):
            with self.subTest(text=text):
                self.assertEqual(self.parse(text), session_grammar.Help())

    def test_a_text_that_is_not_a_session_command_is_refused(self):
        for text in ("/status", "hello", ""):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.parse(text)

    def test_the_grammar_has_no_command_that_switches_a_session_on_or_opens_a_prompt(self):
        commands = {session_grammar.ListSessions, session_grammar.PromptReply, session_grammar.StopSession,
                    session_grammar.Help}
        self.assertEqual(set(session_grammar.SessionCommand.__args__), commands)


if __name__ == "__main__":
    unittest.main()
