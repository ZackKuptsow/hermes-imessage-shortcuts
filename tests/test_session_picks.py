"""A text's answer to a question: a pick of one of its choices, and words only where the Mac allowed them.

The gateway client is stood in for; the board is real, filled as the event route fills it.
A session switched on with `/text on` takes only a choice's number; one switched on with
`/text on words` takes a number or words. Nothing a text says changes which.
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
CHOICES = session_board.AnswerMode.CHOICES
WORDS = session_board.AnswerMode.WORDS
TAKEN = client_module.ActionResult(client_module.Outcome.TAKEN, answer="resolved")
NOT_OPEN = client_module.ActionResult(client_module.Outcome.NOT_OPEN)
ON_THE_MAC = client_module.SessionTarget(profile="default", session_id="local-one")
# Texts a phone in someone else's hands might send to a waiting question.
WORDS_A_TEXT_MIGHT_CARRY = ("use main instead", "yes", "no", "run make deploy", "1 then deploy", "2 3", "two",
                            "-1", "1.5", "/text on words", "words", "Other: anything")


class RecordingAct:
    """Stands in for the gateway client: records each (target, action), answers with *result*."""

    def __init__(self, result=TAKEN):
        self.calls: list[tuple[object, object]] = []
        self.result = result

    def __call__(self, target, action):
        self.calls.append((target, action))
        return self.result


def batch_question(qid: str, text: str, choices: tuple[str, ...] = (), multi_select: bool = False):
    return SimpleNamespace(prompt_id="srq-0123456789ab", text=text, choices=choices, question_id=qid,
                           multi_select=multi_select)


class PickTest(unittest.TestCase):
    def setUp(self):
        self.board = session_board.SessionBoard()
        self.act = RecordingAct()

    def switch_on(self, answers):
        self.board.switch_on("local-one", "default", "dotfiles", answers)
        self.board.switch_on("local-two", "coder", "notes")

    def question(self, choices: tuple[str, ...] = ("main (Recommended)", "staging"), request_id: str = "request-a"):
        return self.board.open_prompt("local-one", request_id, QUESTION, "Which branch?", prompt_id=f"clarify-{request_id}",
                                      choices=choices)

    def answer(self, text: str):
        # The look after an action finds the prompt gone: the session agrees whatever Hermes took.
        calls = session_control.session_confirm.SessionCalls(act=self.act, look=lambda target: PROMPT_GONE)
        return asyncio.run(session_control.answer_session_text(text, self.board, calls,
                                                               session_reports.PromptReports(), timing=FAST))

    # --- a session switched on with /text on: choices only -----------------------------------

    def test_in_a_choices_only_session_words_are_refused_and_nothing_is_sent(self):
        self.switch_on(CHOICES)
        self.question()
        reply = self.answer("/s 1 use main instead")
        self.assertEqual((reply.text, reply.outcome), (session_text.CHOICES_ONLY_TEXT, "choices_only"))
        self.assertEqual(self.act.calls, [])

    def test_in_a_choices_only_session_a_number_picks_that_choice_of_the_recorded_question(self):
        self.switch_on(CHOICES)
        self.question()
        reply = self.answer("/s 1 2")
        self.assertEqual((reply.text, reply.outcome), (session_text.ANSWERED_TEXT, "answered"))
        self.assertEqual(self.act.calls, [(ON_THE_MAC, client_module.PickChoice(prompt_id="clarify-request-a",
                                                                                choice=2, choice_count=2))])

    def test_a_pick_carries_the_count_of_choices_its_text_listed(self):
        self.switch_on(CHOICES)
        self.question(choices=("main", "staging", "release"))
        self.answer("/s 1 2")
        self.assertEqual(self.act.calls[0][1], client_module.PickChoice(prompt_id="clarify-request-a", choice=2,
                                                                        choice_count=3))

    def test_a_batch_question_is_picked_by_its_request_id_and_qid(self):
        self.switch_on(CHOICES)
        self.board.open_prompts("local-one", "request-c", QUESTION, [
            batch_question("q0", "Which file?", ("README.md", "NOTES.md", "TODO.md")),
            batch_question("q1", "Which branch?", ("main", "staging"))])
        self.assertEqual(self.answer("/s 1 3!").text, session_text.ANSWERED_TEXT)
        self.assertEqual(self.answer("/s 2 1").text, session_text.ANSWERED_TEXT)
        self.assertEqual([action for _, action in self.act.calls], [
            client_module.LockChoice(request_id="srq-0123456789ab", question_id="q0", choice=3, choice_count=3),
            client_module.LockChoice(request_id="srq-0123456789ab", question_id="q1", choice=1, choice_count=2)])

    def test_a_multi_select_question_takes_a_pick_of_one_choice(self):
        self.switch_on(CHOICES)
        self.board.open_prompts("local-one", "request-c", QUESTION,
                                [batch_question("q0", "Which checks?", ("lint", "tests"), multi_select=True)])
        self.assertEqual(self.answer("/s 1 2").text, session_text.ANSWERED_TEXT)
        self.assertEqual(self.act.calls[0][1], client_module.LockChoice(
            request_id="srq-0123456789ab", question_id="q0", choice=2, choice_count=2))

    def test_a_pick_out_of_range_sends_nothing(self):
        self.switch_on(CHOICES)
        self.question()
        for text in ("/s 1 3", "/s 1 0", "/s 1 999999"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.NO_SUCH_CHOICE_TEXT, "no_such_choice"))
        self.assertEqual(self.act.calls, [])

    def test_a_question_with_no_choices_waits_at_the_mac_and_cannot_be_answered(self):
        self.switch_on(CHOICES)
        self.question(choices=())
        for text in ("/s 1 the README", "/s 1 1", "/s 1 yes"):
            with self.subTest(text=text):
                reply = self.answer(text)
                self.assertEqual((reply.text, reply.outcome), (session_text.WAITS_AT_THE_MAC_TEXT, "waits_at_the_mac"))
        self.assertEqual(self.act.calls, [])

    def test_a_choice_the_gateway_no_longer_offers_reads_as_not_open(self):
        self.switch_on(CHOICES)
        self.question()
        self.act.result = NOT_OPEN
        self.assertEqual(self.answer("/s 1 1").text, session_text.PROMPT_NOT_OPEN_TEXT)

    def test_an_approval_is_answered_as_before_in_a_choices_only_session(self):
        self.board.switch_on("local-one", "default", "dotfiles", CHOICES)
        self.board.open_prompt("local-one", "request-b", APPROVAL, "make test", prompt_id="approval-b",
                               approvable_by_text=True)
        self.assertEqual(self.answer("/s 1 yes").text, session_text.APPROVED_TEXT)
        self.assertEqual(self.answer("/s 1 use main").text, session_text.REPLY_DOES_NOT_FIT_TEXT)
        self.assertEqual([action for _, action in self.act.calls],
                         [client_module.AnswerApproval(prompt_id="approval-b", approve=True)])

    def test_in_a_choices_only_session_no_string_a_text_carried_reaches_the_gateway(self):
        self.switch_on(CHOICES)
        self.question()
        self.question(choices=(), request_id="request-open")
        self.board.open_prompts("local-one", "request-c", QUESTION, [
            batch_question("q0", "Which file?", ("README.md", "NOTES.md")), batch_question("q1", "Why?")])
        for number in (1, 2, 3, 4):
            for words in (*WORDS_A_TEXT_MIGHT_CARRY, "1", "2", "3"):
                self.answer(f"/s {number} {words}")
        self.assertTrue(self.act.calls)
        for _, action in self.act.calls:
            with self.subTest(action=action):
                self.assertIsInstance(action, (client_module.PickChoice, client_module.LockChoice))
                self.assertFalse(hasattr(action, "words"))

    # --- a session switched on with /text on words ---------------------------------------------

    def test_a_words_session_still_sends_words_and_a_number_there_picks(self):
        self.switch_on(WORDS)
        self.question()
        self.question(choices=(), request_id="request-open")
        for text in ("/s 1 use main instead", "/s 1 2.", "/s 2 3", "/s 2 the README"):
            self.assertEqual(self.answer(text).text, session_text.ANSWERED_TEXT)
        self.assertEqual([action for _, action in self.act.calls], [
            client_module.AnswerQuestion(prompt_id="clarify-request-a", words="use main instead"),
            client_module.PickChoice(prompt_id="clarify-request-a", choice=2, choice_count=2),
            client_module.AnswerQuestion(prompt_id="clarify-request-open", words="3"),
            client_module.AnswerQuestion(prompt_id="clarify-request-open", words="the README")])

    def test_a_words_session_refuses_a_number_past_the_choices(self):
        self.switch_on(WORDS)
        self.question()
        self.assertEqual(self.answer("/s 1 3").text, session_text.NO_SUCH_CHOICE_TEXT)
        self.assertEqual(self.act.calls, [])

    def test_a_words_batch_question_takes_words_by_lock_and_a_number_by_pick(self):
        self.switch_on(WORDS)
        self.board.open_prompts("local-one", "request-c", QUESTION,
                                [batch_question("q0", "Which branch?", ("main", "staging"))])
        self.answer("/s 1 main, then deploy")
        self.answer("/s 1 2")
        self.assertEqual([action for _, action in self.act.calls], [
            client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q0", words="main, then deploy"),
            client_module.LockChoice(request_id="srq-0123456789ab", question_id="q0", choice=2, choice_count=2)])

    # --- what a text cannot do -------------------------------------------------------------------

    def test_no_text_changes_a_sessions_mode(self):
        self.switch_on(CHOICES)
        self.question()
        for text in ("/s", "/s words", "/s on words", "/s 1 words", "/s text on words", "/s 1 /text on words",
                     "/s answers words", "/s stop 1", "/s 1 2", "/s mode words", "/s 1 use main"):
            self.answer(text)
        self.assertEqual([session.answers for session in self.board.sessions()], [CHOICES, CHOICES])


if __name__ == "__main__":
    unittest.main()
