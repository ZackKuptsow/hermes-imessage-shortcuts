"""The texts session control sends: a prompt's text, the list, and the fixed lines.

Plain text, short, with no Markdown; the wording is pinned here so a change to it is a
deliberate one.
"""

from __future__ import annotations

import unittest

from support import plugin_module

session_board = plugin_module("session_board")
session_text = plugin_module("session_text")

APPROVAL = session_board.PromptKind.APPROVAL
QUESTION = session_board.PromptKind.QUESTION
CHOICES = session_board.AnswerMode.CHOICES
WORDS = session_board.AnswerMode.WORDS
WAITS = ("It offers no choices to pick, so it waits at the Mac. Typed in the session, /text on words would let a "
         "text answer it in words.")


def prompt(number: int, kind, text: str, session_id: str = "local-one", request_id: str = "request-a",
           choices: tuple[str, ...] = (), multi_select: bool = False, approvable_by_text: bool | None = None):
    """An open prompt; an approval is one a text may approve unless *approvable_by_text* says otherwise."""
    approvable = kind is APPROVAL if approvable_by_text is None else approvable_by_text
    return session_board.OpenPrompt(number=number, session_id=session_id, request_id=request_id, kind=kind, text=text,
                                    prompt_id=f"prompt-{number}", choices=choices, multi_select=multi_select,
                                    approvable_by_text=approvable)


def session(number: int, label: str, session_id: str = "local-one", answers=CHOICES):
    return session_board.SwitchedOnSession(number=number, session_id=session_id, profile="default", label=label,
                                           answers=answers)


class PromptTextTest(unittest.TestCase):
    def compose(self, opened, label: str = "dotfiles", answers=CHOICES) -> str:
        return session_text.compose_prompt_text(opened, label, answers)

    def test_a_question_with_choices_lists_them_numbered_and_says_how_to_pick_one(self):
        self.assertEqual(self.compose(prompt(3, QUESTION, "Which branch?", choices=("main (Recommended)", "stag\ning"))),
                         "Question 3 from dotfiles:\nWhich branch?\n1. main (Recommended)\n2. stag ing\n\n"
                         "To pick a choice: /s 3 1")

    def test_in_a_words_session_a_question_with_choices_takes_a_pick_or_words(self):
        self.assertEqual(self.compose(prompt(3, QUESTION, "Which branch?", choices=("main", "staging")), answers=WORDS),
                         "Question 3 from dotfiles:\nWhich branch?\n1. main\n2. staging\n\n"
                         "To pick a choice: /s 3 1, or to answer in words: /s 3 your answer")

    def test_in_a_words_session_a_question_with_no_choices_takes_words(self):
        self.assertEqual(self.compose(prompt(3, QUESTION, "Which file?"), answers=WORDS),
                         "Question 3 from dotfiles:\nWhich file?\n\nTo answer: /s 3 your answer")

    def test_in_a_choices_only_session_a_question_with_no_choices_waits_at_the_mac(self):
        self.assertEqual(self.compose(prompt(3, QUESTION, "Which file?")),
                         f"Question 3 from dotfiles:\nWhich file?\n\n{WAITS}")

    def test_a_multi_select_question_says_a_text_picks_one_choice(self):
        multi = prompt(3, QUESTION, "Which checks?", choices=("lint", "tests"), multi_select=True)
        self.assertEqual(self.compose(multi), "Question 3 from dotfiles:\nWhich checks?\n1. lint\n2. tests\n\n"
                                              "To pick one choice (more can be picked at the Mac): /s 3 1")
        self.assertTrue(self.compose(multi, answers=WORDS).endswith(
            "To pick one choice (more can be picked at the Mac): /s 3 1, or to answer in words: /s 3 your answer"))

    def test_an_approval_says_its_number_the_label_the_command_and_both_replies_in_either_mode(self):
        for answers in (CHOICES, WORDS):
            with self.subTest(answers=answers):
                self.assertEqual(self.compose(prompt(4, APPROVAL, "make test"), answers=answers),
                                 "Approval 4 from dotfiles:\nmake test\n\nTo run it once: /s 4 yes\nTo deny it: /s 4 no")

    def test_a_blank_label_reads_as_a_session_and_a_label_is_one_line(self):
        self.assertTrue(self.compose(prompt(3, QUESTION, "Which?"), "  ").startswith("Question 3 from a session:\n"))
        self.assertTrue(self.compose(prompt(3, QUESTION, "Which?"), "dot\nfiles ").startswith(
            "Question 3 from dot files:\n"))

    def test_an_approval_lists_no_choices(self):
        text = self.compose(prompt(4, APPROVAL, "make test", choices=("once", "always")), "x")
        self.assertNotIn("1. once", text)

    def test_the_prompt_is_trimmed_and_otherwise_kept_as_the_gateway_holds_it(self):
        text = self.compose(prompt(4, APPROVAL, "  rm -rf *.log `date`\n"))
        self.assertIn("\nrm -rf *.log `date`\n\n", text)


class BatchTextTest(unittest.TestCase):
    """One text per prompt_opened: a batch of questions lists each under its own number."""

    def compose(self, opened, label: str = "dotfiles", answers=CHOICES) -> str:
        return session_text.compose_prompts_text(opened, label, answers)

    def test_a_batch_of_one_reads_as_a_single_question(self):
        alone = prompt(3, QUESTION, "Which branch?", choices=("main", "staging"))
        for answers in (CHOICES, WORDS):
            with self.subTest(answers=answers):
                self.assertEqual(self.compose((alone,), answers=answers),
                                 session_text.compose_prompt_text(alone, "dotfiles", answers))

    def test_an_approval_reads_as_it_always_has(self):
        self.assertEqual(self.compose((prompt(4, APPROVAL, "make test"),)),
                         "Approval 4 from dotfiles:\nmake test\n\nTo run it once: /s 4 yes\nTo deny it: /s 4 no")

    def test_a_batch_of_three_lists_each_question_with_its_number_choices_and_how_to_answer_it(self):
        batch = (prompt(5, QUESTION, "Which branch?", choices=("main", "stag\ning")),
                 prompt(6, QUESTION, " Which file?\n"), prompt(7, QUESTION, "Run the tests first?", choices=("yes",)))
        self.assertEqual(self.compose(batch, "dot\nfiles"), (
            "3 questions from dot files:\n"
            "\n"
            "Question 5:\nWhich branch?\n1. main\n2. stag ing\nTo pick a choice: /s 5 1\n"
            "\n"
            f"Question 6:\nWhich file?\n{WAITS}\n"
            "\n"
            "Question 7:\nRun the tests first?\n1. yes\nTo pick a choice: /s 7 1\n"
            "\n"
            "Each question needs its own reply."))
        self.assertIn("Question 6:\nWhich file?\nTo answer: /s 6 your answer\n", self.compose(batch, answers=WORDS))

    def test_a_batch_text_carries_no_markdown_of_its_own(self):
        batch = (prompt(5, QUESTION, "Which branch?", choices=("main",)), prompt(6, QUESTION, "Which file?"))
        for answers in (CHOICES, WORDS):
            text = self.compose(batch, answers=answers)
            for mark in ("*", "_", "`", "#", "[", "<"):
                with self.subTest(answers=answers, mark=mark):
                    self.assertNotIn(mark, text)


class ListTextTest(unittest.TestCase):
    def test_one_line_per_session_with_its_number_label_mode_and_what_it_waits_on(self):
        listed = [(session(1, "dotfiles"), (prompt(3, QUESTION, "Which?"), prompt(5, APPROVAL, "make test"))),
                  (session(2, "notes", "local-two", WORDS), ())]
        self.assertEqual(session_text.compose_session_list(listed),
                         "Session 1, dotfiles (choices only): question 3, approval 5\n"
                         "Session 2, notes (choices or words): nothing waiting")

    def test_with_no_session_switched_on_it_says_so(self):
        self.assertEqual(session_text.compose_session_list([]), "No session is switched on for texts.")

    def test_a_blank_label_reads_as_a_session(self):
        self.assertEqual(session_text.compose_session_list([(session(1, ""), ())]),
                         "Session 1, a session (choices only): nothing waiting")


class FixedLinesTest(unittest.TestCase):
    def test_the_fixed_lines(self):
        self.assertEqual(session_text.HELP_TEXT,
                         "Session commands: /s lists them. /s 4 yes or /s 4 no answers approval 4. "
                         "/s 3 1 picks choice 1 of question 3, and in a session that takes words, /s 3 and your words "
                         "answers it. /s stop 2 stops session 2.")
        self.assertEqual(session_text.CHOICES_ONLY_TEXT,
                         "That session takes only a choice's number, like /s 3 1, so nothing was sent.")
        self.assertEqual(session_text.NO_SUCH_CHOICE_TEXT,
                         "That question has no choice with that number, so nothing was sent.")
        self.assertEqual(session_text.WAITS_AT_THE_MAC_TEXT,
                         "That question offers no choices and its session takes no words, so it waits at the Mac "
                         "and nothing was sent.")
        self.assertEqual(session_text.PROMPT_NOT_OPEN_TEXT, "That prompt is not open, so nothing was sent.")
        self.assertEqual(session_text.REPLY_DOES_NOT_FIT_TEXT,
                         "An approval takes yes or no, so nothing was sent.")
        self.assertEqual(session_text.SESSION_NOT_LISTED_TEXT, "That session is not on the list, so nothing was stopped.")
        self.assertEqual(session_text.GATEWAY_FAILED_TEXT,
                         "The gateway at the Mac could not be reached or refused, so nothing was done.")
        self.assertEqual(session_text.ANSWERED_TEXT, "Done: answered.")
        self.assertEqual(session_text.APPROVED_TEXT, "Done: approved once.")
        self.assertEqual(session_text.DENIED_TEXT, "Done: denied.")
        self.assertEqual(session_text.STOPPED_TEXT, "Done: stopped.")

    def test_no_text_carries_markdown(self):
        lines = [value for name, value in vars(session_text).items() if name.endswith("_TEXT")]
        self.assertEqual(len(lines), 14)
        for line in lines:
            for mark in ("*", "_", "`", "#", "[", "<", "\n"):
                with self.subTest(line=line, mark=mark):
                    self.assertNotIn(mark, line)


if __name__ == "__main__":
    unittest.main()
