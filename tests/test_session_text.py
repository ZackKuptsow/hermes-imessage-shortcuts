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


def prompt(number: int, kind, text: str, session_id: str = "local-one", request_id: str = "request-a",
           choices: tuple[str, ...] = ()):
    return session_board.OpenPrompt(number=number, session_id=session_id, request_id=request_id, kind=kind, text=text,
                                    prompt_id=f"prompt-{number}", choices=choices)


def session(number: int, label: str, session_id: str = "local-one"):
    return session_board.SwitchedOnSession(number=number, session_id=session_id, profile="default", label=label)


class PromptTextTest(unittest.TestCase):
    def test_a_question_says_its_number_the_label_the_question_and_how_to_answer(self):
        self.assertEqual(session_text.compose_prompt_text(prompt(3, QUESTION, "Which branch?"), "dotfiles"),
                         "Question 3 from dotfiles:\nWhich branch?\n\nTo answer: /s 3 your answer")

    def test_an_approval_says_its_number_the_label_the_command_and_both_replies(self):
        self.assertEqual(session_text.compose_prompt_text(prompt(4, APPROVAL, "make test"), "dotfiles"),
                         "Approval 4 from dotfiles:\nmake test\n\nTo run it once: /s 4 yes\nTo deny it: /s 4 no")

    def test_a_blank_label_reads_as_a_session_and_a_label_is_one_line(self):
        self.assertTrue(session_text.compose_prompt_text(prompt(3, QUESTION, "Which?"), "  ").startswith(
            "Question 3 from a session:\n"))
        self.assertTrue(session_text.compose_prompt_text(prompt(3, QUESTION, "Which?"), "dot\nfiles ").startswith(
            "Question 3 from dot files:\n"))

    def test_a_questions_offered_choices_follow_it_one_to_a_line(self):
        text = session_text.compose_prompt_text(prompt(3, QUESTION, "Which branch?", choices=("main", "stag\ning")),
                                                "dotfiles")
        self.assertEqual(text, "Question 3 from dotfiles:\nWhich branch?\nChoices:\n- main\n- stag ing\n\n"
                               "To answer: /s 3 your answer")

    def test_an_approval_lists_no_choices(self):
        text = session_text.compose_prompt_text(prompt(4, APPROVAL, "make test", choices=("once", "always")), "x")
        self.assertNotIn("Choices", text)

    def test_the_prompt_is_trimmed_and_otherwise_kept_as_the_gateway_holds_it(self):
        text = session_text.compose_prompt_text(prompt(4, APPROVAL, "  rm -rf *.log `date`\n"), "dotfiles")
        self.assertIn("\nrm -rf *.log `date`\n\n", text)


class BatchTextTest(unittest.TestCase):
    """One text per prompt_opened: a batch of questions lists each under its own number."""

    def test_a_batch_of_one_reads_as_a_single_question(self):
        alone = prompt(3, QUESTION, "Which branch?", choices=("main", "staging"))
        self.assertEqual(session_text.compose_prompts_text((alone,), "dotfiles"),
                         session_text.compose_prompt_text(alone, "dotfiles"))

    def test_an_approval_reads_as_it_always_has(self):
        approval = prompt(4, APPROVAL, "make test")
        self.assertEqual(session_text.compose_prompts_text((approval,), "dotfiles"),
                         "Approval 4 from dotfiles:\nmake test\n\nTo run it once: /s 4 yes\nTo deny it: /s 4 no")

    def test_a_batch_of_three_lists_each_question_with_its_number_and_choices_and_how_to_answer_each(self):
        batch = (prompt(5, QUESTION, "Which branch?", choices=("main", "stag\ning")),
                 prompt(6, QUESTION, " Which file?\n"), prompt(7, QUESTION, "Run the tests first?", choices=("yes",)))
        self.assertEqual(session_text.compose_prompts_text(batch, "dot\nfiles"), (
            "3 questions from dot files:\n"
            "\n"
            "Question 5:\nWhich branch?\nChoices:\n- main\n- stag ing\n"
            "\n"
            "Question 6:\nWhich file?\n"
            "\n"
            "Question 7:\nRun the tests first?\nChoices:\n- yes\n"
            "\n"
            "Each needs its own answer: /s 5 your answer, /s 6 your answer, /s 7 your answer"))

    def test_a_batch_text_carries_no_markdown_of_its_own(self):
        batch = (prompt(5, QUESTION, "Which branch?", choices=("main",)), prompt(6, QUESTION, "Which file?"))
        text = session_text.compose_prompts_text(batch, "dotfiles")
        for mark in ("*", "_", "`", "#", "[", "<"):
            with self.subTest(mark=mark):
                self.assertNotIn(mark, text)


class ListTextTest(unittest.TestCase):
    def test_one_line_per_session_with_its_number_label_and_what_it_waits_on(self):
        listed = [(session(1, "dotfiles"), (prompt(3, QUESTION, "Which?"), prompt(5, APPROVAL, "make test"))),
                  (session(2, "notes", "local-two"), ())]
        self.assertEqual(session_text.compose_session_list(listed),
                         "Session 1, dotfiles: question 3, approval 5\nSession 2, notes: nothing waiting")

    def test_with_no_session_switched_on_it_says_so(self):
        self.assertEqual(session_text.compose_session_list([]), "No session is switched on for texts.")

    def test_a_blank_label_reads_as_a_session(self):
        self.assertEqual(session_text.compose_session_list([(session(1, ""), ())]),
                         "Session 1, a session: nothing waiting")


class FixedLinesTest(unittest.TestCase):
    def test_the_fixed_lines(self):
        self.assertEqual(session_text.HELP_TEXT,
                         "Session commands: /s lists them. /s 4 yes or /s 4 no answers approval 4. "
                         "/s 3 and your words answers question 3. /s stop 2 stops session 2.")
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
        self.assertEqual(len(lines), 10)
        for line in lines:
            for mark in ("*", "_", "`", "#", "[", "<"):
                with self.subTest(line=line, mark=mark):
                    self.assertNotIn(mark, line)


if __name__ == "__main__":
    unittest.main()
