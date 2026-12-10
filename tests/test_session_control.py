"""A session command's flow: from the text to the one gateway action, and the line texted back.

The gateway client is stood in for; the board is real, filled as the event route fills it.
"""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from session_stand_ins import FAST, PROMPT_GONE
from support import plugin_module

client_module = plugin_module("gateway_session_client")
session_board = plugin_module("session_board")
session_control = plugin_module("session_control")
session_reports = plugin_module("session_reports")
session_text = plugin_module("session_text")

APPROVAL = session_board.PromptKind.APPROVAL
QUESTION = session_board.PromptKind.QUESTION
TAKEN = client_module.ActionResult(client_module.Outcome.TAKEN, answer="resolved")
NOT_OPEN = client_module.ActionResult(client_module.Outcome.NOT_OPEN)
FAILED = client_module.ActionResult(client_module.Outcome.FAILED, "OSError")


class RecordingAct:
    """Stands in for the gateway client: records each (target, action), answers with *result*."""

    def __init__(self, result=TAKEN):
        self.calls: list[tuple[object, object]] = []
        self.result = result

    def __call__(self, target, action):
        self.calls.append((target, action))
        return self.result


class SessionControlTest(unittest.TestCase):
    def setUp(self):
        self.board = session_board.SessionBoard()
        # A session switched on with `/text on words`: words go as typed (choices-only: test_session_picks.py).
        self.board.switch_on("local-one", "default", "dotfiles", session_board.AnswerMode.WORDS)
        self.board.switch_on("local-two", "coder", "notes")
        self.question = self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?",
                                               prompt_id="clarify-a")
        self.approval = self.board.open_prompt("local-two", "request-b", APPROVAL, "make test", prompt_id="approval-b",
                                               approvable_by_text=True)
        self.act = RecordingAct()

    def answer(self, text: str):
        # The look after an action finds the prompt gone: the session agrees whatever Hermes took.
        calls = session_control.session_confirm.SessionCalls(act=self.act, look=lambda target: PROMPT_GONE)
        return asyncio.run(session_control.answer_session_text(text, self.board, calls,
                                                               session_reports.PromptReports(), timing=FAST))

    # --- reading the board ---------------------------------------------------------------

    def test_slash_s_lists_the_board_and_reaches_no_gateway(self):
        reply = self.answer("/s")
        self.assertEqual(reply.text, "Session 1, dotfiles (choices or words): question 1\n"
                                     "Session 2, notes (choices only): approval 2")
        self.assertEqual(reply.outcome, "listed")
        self.assertEqual(self.act.calls, [])

    def test_anything_else_beginning_slash_s_gets_help_and_reaches_no_gateway(self):
        for text in ("/s hello", "/s 1", "/s stop", "/s on local-three"):
            with self.subTest(text=text):
                self.assertEqual(self.answer(text).text, session_text.HELP_TEXT)
        self.assertEqual(self.act.calls, [])

    # --- answering ------------------------------------------------------------------------

    def test_words_answer_a_question_in_its_sessions_own_profile(self):
        reply = self.answer("/s 1 Use the main branch.")
        self.assertEqual((reply.text, reply.outcome), (session_text.ANSWERED_TEXT, "answered"))
        self.assertEqual(self.act.calls, [(client_module.SessionTarget(profile="default", session_id="local-one"),
                                           client_module.AnswerQuestion(prompt_id="clarify-a",
                                                                        words="Use the main branch."))])

    def test_yes_and_no_are_words_to_a_question(self):
        self.answer("/s 1 yes")
        self.assertEqual(self.act.calls[0][1], client_module.AnswerQuestion(prompt_id="clarify-a", words="yes"))

    # --- the sanitize stage runs before the grammar ------------------------------------------

    def test_hidden_characters_are_stripped_before_the_grammar_reads_the_text(self):
        # Each built from its code point: an escape would put the character in the compiled file.
        zero_width_space, soft_hyphen, right_to_left = chr(0x200B), chr(0xAD), chr(0x202E)
        byte_order_mark, zero_width_joiner = chr(0xFEFF), chr(0x200D)
        self.answer(f"/s 1{zero_width_space} Use the{soft_hyphen} main{right_to_left} branch.{byte_order_mark}")
        self.answer(f"/s 2 yes{zero_width_joiner}")
        self.assertEqual([action for _, action in self.act.calls], [
            client_module.AnswerQuestion(prompt_id="clarify-a", words="Use the main branch."),
            client_module.AnswerApproval(prompt_id="approval-b", approve=True)])

    def test_a_text_that_is_no_session_command_once_sanitized_gets_help(self):
        reply = self.answer("/s\t1 yes")
        self.assertEqual((reply.text, reply.outcome), (session_text.HELP_TEXT, "help"))
        self.assertEqual(self.act.calls, [])

    def test_a_words_answer_over_the_cap_is_refused_whole_and_nothing_is_sent(self):
        for text in ("/s 1 " + "x" * 1001, "/s 1 " + "y" * 600 + "\n" + "z" * 400):
            with self.subTest(length=len(text)):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.ANSWER_TOO_LONG_TEXT, "too_long"))
        self.assertEqual(self.act.calls, [])

    def test_the_cap_counts_what_is_left_once_sanitized(self):
        self.answer("/s 1 " + "x" * 1000 + chr(0x200B) * 5)
        self.assertEqual(self.act.calls[0][1], client_module.AnswerQuestion(prompt_id="clarify-a", words="x" * 1000))

    def test_a_batch_questions_words_are_capped_too(self):
        self.open_batch()
        reply = self.answer("/s 3 " + "x" * 1001)
        self.assertEqual(reply.text, session_text.ANSWER_TOO_LONG_TEXT)
        self.assertEqual(self.act.calls, [])

    # --- a batch question is locked, by its request id and its own qid -----------------------

    def open_batch(self) -> tuple:
        questions = [SimpleNamespace(prompt_id="srq-0123456789ab", text=text, choices=(), question_id=qid,
                                     multi_select=False)
                     for qid, text in (("q0", "Which branch?"), ("q1", "Which file?"), ("q2", "Tests first?"))]
        return self.board.open_prompts("local-one", "request-c", QUESTION, questions)

    def test_each_question_of_a_batch_is_locked_by_its_own_qid(self):
        batch = self.open_batch()
        self.assertEqual([prompt.number for prompt in batch], [3, 4, 5])
        for number, qid, words in ((4, "q1", "README.md"), (3, "q0", "main"), (5, "q2", "yes")):
            with self.subTest(number=number):
                self.act.calls.clear()
                reply = self.answer(f"/s {number} {words}")
                self.assertEqual((reply.text, reply.outcome), (session_text.ANSWERED_TEXT, "answered"))
                self.assertEqual(self.act.calls, [(
                    client_module.SessionTarget(profile="default", session_id="local-one"),
                    client_module.LockAnswer(request_id="srq-0123456789ab", question_id=qid, words=words))])

    def test_a_second_answer_to_a_batch_question_locks_it_again(self):
        self.open_batch()
        self.answer("/s 3 main")
        self.answer("/s 3 staging")
        self.assertEqual([action.words for _, action in self.act.calls], ["main", "staging"])

    def test_an_expired_or_withdrawn_batch_question_gets_the_not_open_line(self):
        self.open_batch()
        self.act.result = NOT_OPEN
        reply = self.answer("/s 4 README.md")
        self.assertEqual((reply.text, reply.outcome), (session_text.PROMPT_NOT_OPEN_TEXT, "not_open"))

    def test_yes_approves_once_and_no_denies(self):
        cases = {"/s 2 yes": (True, session_text.APPROVED_TEXT, "approved"),
                 "/s 2 No.": (False, session_text.DENIED_TEXT, "denied")}
        for text, (approve, expected, outcome) in cases.items():
            with self.subTest(text=text):
                self.act.calls.clear()
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (expected, outcome))
                self.assertEqual(self.act.calls, [(client_module.SessionTarget(profile="coder", session_id="local-two"),
                                                   client_module.AnswerApproval(prompt_id="approval-b",
                                                                                approve=approve))])

    def test_words_that_are_not_yes_or_no_do_not_fit_an_approval_and_nothing_is_sent(self):
        for text in ("/s 2 yes please", "/s 2 no, run ls -la instead", "/s 2 always"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.REPLY_DOES_NOT_FIT_TEXT, "does_not_fit"))
        self.assertEqual(self.act.calls, [])

    def test_a_number_that_is_not_open_sends_nothing(self):
        self.board.close_prompt("local-one", "request-a")
        for text in ("/s 1 Use main", "/s 3 yes", "/s 0 yes", "/s 999999 no"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.PROMPT_NOT_OPEN_TEXT, "not_open"))
        self.assertEqual(self.act.calls, [])

    def test_a_prompt_the_attach_does_not_show_reads_as_not_open(self):
        self.act.result = NOT_OPEN
        self.assertEqual(self.answer("/s 1 Use main").text, session_text.PROMPT_NOT_OPEN_TEXT)

    def test_a_gateway_that_cannot_be_reached_or_refuses_gets_the_fixed_line(self):
        self.act.result = FAILED
        for text in ("/s 1 Use main", "/s 2 yes", "/s stop 1"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.GATEWAY_FAILED_TEXT, "failed: OSError"))

    # --- stopping -------------------------------------------------------------------------

    def test_stop_interrupts_that_session_of_the_list(self):
        self.act.result = client_module.ActionResult(client_module.Outcome.TAKEN, answer="handle", ended=True)
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), (session_text.STOPPED_TEXT, "stopped"))
        self.assertEqual(self.act.calls, [(client_module.SessionTarget(profile="coder", session_id="local-two"),
                                           client_module.StopTurn())])

    def test_a_session_number_not_on_the_list_stops_nothing(self):
        self.board.switch_off("local-one")
        for text in ("/s stop 1", "/s stop 3", "/s stop 0"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.SESSION_NOT_LISTED_TEXT, "not_listed"))
        self.assertEqual(self.act.calls, [])

    # --- what a text cannot do ------------------------------------------------------------

    def test_no_text_changes_the_board(self):
        before = (self.board.sessions(), self.board.prompts_of("local-one"), self.board.prompts_of("local-two"))
        for text in ("/s", "/s 1 Use main", "/s 2 yes", "/s 2 no", "/s stop 1", "/s on local-three default x",
                     "/s open 9 question hi", "/s hello"):
            self.answer(text)
        self.assertEqual((self.board.sessions(), self.board.prompts_of("local-one"),
                          self.board.prompts_of("local-two")), before)
        self.assertIsNone(self.board.session_for("local-three"))

    def test_the_gateway_action_and_the_look_run_off_the_event_loop(self):
        loop_threads = []

        def where() -> str:
            try:
                asyncio.get_running_loop()
                return "on the loop"
            except RuntimeError:
                return "off the loop"

        def act(target, action):
            loop_threads.append(("act", where()))
            return TAKEN

        def look(target):
            loop_threads.append(("look", where()))
            return PROMPT_GONE

        calls = session_control.session_confirm.SessionCalls(act=act, look=look)
        asyncio.run(session_control.answer_session_text("/s 1 Use main", self.board, calls,
                                                        session_reports.PromptReports(), timing=FAST))
        self.assertEqual(loop_threads, [("act", "off the loop"), ("look", "off the loop")])


if __name__ == "__main__":
    unittest.main()
