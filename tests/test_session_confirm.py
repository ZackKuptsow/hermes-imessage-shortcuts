"""A reply to an answer, an approval or a pick is composed only from what was confirmed.

Confirmation is Hermes's own answer to the action call that it took it, and a look at the
session afterwards that agrees: the session's report of how the wait ended (`prompt_closed`'s
outcome), or when that has not come, a fresh attach that no longer lists the prompt. The
gateway calls are stood in for (`RecordingCalls`); the board and the report store are real.
"""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from session_stand_ins import FAST, PROMPT_GONE, TAKEN, RecordingCalls
from support import plugin_module

client_module = plugin_module("gateway_session_client")
session_board = plugin_module("session_board")
session_control = plugin_module("session_control")
session_reports = plugin_module("session_reports")
session_text = plugin_module("session_text")

Outcome = client_module.Outcome
ActionResult = client_module.ActionResult
QUESTION = session_board.PromptKind.QUESTION
APPROVAL = session_board.PromptKind.APPROVAL
FAILED = ActionResult(Outcome.FAILED, "OSError")
UNKNOWN = ActionResult(Outcome.UNKNOWN, "TimeoutError")
ALREADY_RESOLVED = ActionResult(Outcome.REFUSED, answer="already_resolved")
STILL_OPEN = client_module.SessionLook(reached=True, running=True, open_ids=frozenset({"clarify-a", "approval-b",
                                                                                       "srq-0123456789ab"}))
UNREACHED = client_module.SessionLook(reached=False, reason="OSError")
NOT_CONFIRMED_ANSWER = ("Your answer to question 1 was sent, but the session did not confirm it. "
                        "Check the session at the Mac.")


class ConfirmationHarness(unittest.TestCase):
    def setUp(self):
        self.board = session_board.SessionBoard()
        self.board.switch_on("local-one", "default", "dotfiles", session_board.AnswerMode.WORDS)
        self.board.switch_on("local-two", "coder", "notes")
        self.question = self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?",
                                               prompt_id="clarify-a", choices=("main", "staging"))
        self.approval = self.board.open_prompt("local-two", "request-b", APPROVAL, "make test", prompt_id="approval-b",
                                               approvable_by_text=True)
        self.reports = session_reports.PromptReports()
        self.gateway = RecordingCalls()

    def answer(self, text: str):
        return asyncio.run(session_control.answer_session_text(text, self.board, self.gateway.session_calls(),
                                                               self.reports, timing=FAST))

    def report_after_act(self, session_id: str, request_id: str, outcome: str) -> None:
        """The session's prompt_closed arrives once the action call has gone out, as Hermes fires it."""
        self.gateway.after_act = lambda target, action: self.reports.record(session_id, request_id, outcome)


class DoneNeedsHermesAndTheSessionTest(ConfirmationHarness):
    def test_an_answer_taken_and_reported_submitted_is_done_without_a_look(self):
        self.report_after_act("local-one", "request-a", "submitted")
        reply = self.answer("/s 1 Use main")
        self.assertEqual((reply.text, reply.outcome), ("Done: answered.", "answered"))
        self.assertEqual(self.gateway.methods(), ["act"])

    def test_an_approval_or_a_deny_reported_as_sent_is_done(self):
        for text, outcome, line in (("/s 2 yes", "once", "Done: approved once."), ("/s 2 no", "deny", "Done: denied.")):
            with self.subTest(text=text):
                self.reports = session_reports.PromptReports()
                self.report_after_act("local-two", "request-b", outcome)
                self.assertEqual(self.answer(text).text, line)

    def test_with_no_report_a_fresh_attach_that_no_longer_lists_the_prompt_agrees(self):
        self.gateway.looks = [PROMPT_GONE]
        reply = self.answer("/s 1 2")
        self.assertEqual((reply.text, reply.outcome), ("Done: answered.", "answered"))
        self.assertEqual(self.gateway.methods(), ["act", "look"])

    def test_taken_but_still_listed_is_not_confirmed(self):
        self.gateway.looks = [STILL_OPEN]
        reply = self.answer("/s 1 Use main")
        self.assertEqual((reply.text, reply.outcome), (NOT_CONFIRMED_ANSWER, "not_confirmed"))

    def test_taken_but_the_look_cannot_be_had_is_not_confirmed(self):
        self.gateway.looks = [UNREACHED]
        self.assertEqual(self.answer("/s 1 Use main").text, NOT_CONFIRMED_ANSWER)

    def test_each_kind_of_action_names_what_was_sent_when_unconfirmed(self):
        self.gateway.looks = [STILL_OPEN]
        cases = {"/s 1 2": "Your pick for question 1 was sent", "/s 2 yes": "Approve once for approval 2 was sent",
                 "/s 2 no": "Deny for approval 2 was sent"}
        for text, opening in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.answer(text).text,
                                 f"{opening}, but the session did not confirm it. Check the session at the Mac.")

    def test_a_report_of_another_ending_says_so_and_never_done(self):
        cases = {"timeout": session_text.ENDED_TIMED_OUT_TEXT, "timed_out": session_text.ENDED_TIMED_OUT_TEXT,
                 "cancelled": session_text.ENDED_CANCELLED_TEXT, "deny": session_text.ENDED_ANSWERED_TEXT,
                 "session": session_text.ENDED_ANSWERED_TEXT, "error": session_text.ENDED_WITHOUT_ANSWER_TEXT,
                 "notify_failed": session_text.ENDED_WITHOUT_ANSWER_TEXT,
                 "unknown": session_text.ENDED_WITHOUT_ANSWER_TEXT}
        for outcome, line in cases.items():
            with self.subTest(outcome=outcome):
                self.reports = session_reports.PromptReports()
                self.report_after_act("local-two", "request-b", outcome)
                reply = self.answer("/s 2 yes")
                self.assertEqual((reply.text, reply.outcome), (line, "ended_another_way"))

    def test_a_forged_report_alone_never_makes_a_done_line(self):
        self.reports.record("local-one", "request-a", "submitted")
        for result in (FAILED, ALREADY_RESOLVED, ActionResult(Outcome.NOT_OPEN)):
            with self.subTest(result=result.outcome):
                self.gateway.result = result
                self.assertNotIn("Done", self.answer("/s 1 Use main").text)


class RetriesTest(ConfirmationHarness):
    def test_a_failure_before_any_call_is_retried_three_times_in_all(self):
        self.gateway.results = [FAILED]
        reply = self.answer("/s 1 Use main")
        self.assertEqual((reply.text, reply.outcome), (session_text.GATEWAY_FAILED_TEXT, "failed: OSError"))
        self.assertEqual(self.gateway.methods(), ["act"] * 3)
        self.assertEqual(session_text.GATEWAY_FAILED_TEXT,
                         "The gateway at the Mac could not be reached after 3 tries, so nothing was sent.")

    def test_a_retry_before_any_call_that_then_lands_says_it_was_retried(self):
        self.gateway.results = [FAILED, TAKEN]
        reply = self.answer("/s 1 Use main")
        self.assertEqual((reply.text, reply.outcome), ("Done after a retry: answered.", "answered_after_retry"))
        self.assertEqual(self.gateway.methods(), ["act", "act", "look"])

    def test_the_attempts_pause_a_short_growing_while(self):
        self.assertEqual(session_control.session_confirm.ATTEMPT_PAUSES, (0.5, 1.0))
        self.assertEqual(session_control.session_confirm.TIMING.attempt_pauses, (0.5, 1.0))

    def test_after_a_lost_answer_a_fresh_look_comes_before_the_same_answer_is_sent_once_more(self):
        self.gateway.results = [UNKNOWN, TAKEN]
        self.gateway.looks = [STILL_OPEN, PROMPT_GONE]
        reply = self.answer("/s 1 Use main")
        self.assertEqual((reply.text, reply.outcome), ("Done after a retry: answered.", "answered_after_retry"))
        self.assertEqual(self.gateway.methods(), ["act", "look", "act", "look"])
        self.assertEqual(self.gateway.calls[0], self.gateway.calls[1])

    def test_after_a_lost_answer_a_prompt_no_longer_open_is_not_sent_again(self):
        self.gateway.results = [UNKNOWN]
        for looks in ([PROMPT_GONE], [UNREACHED]):
            with self.subTest(looks=looks):
                self.gateway.log.clear()
                self.gateway.looks = looks
                reply = self.answer("/s 1 Use main")
                self.assertEqual((reply.text, reply.outcome), (NOT_CONFIRMED_ANSWER, "not_confirmed"))
                self.assertEqual(self.gateway.methods(), ["act", "look"])

    def test_after_a_lost_answer_a_matching_report_is_still_not_confirmed(self):
        # Without Hermes's answer, a matching report cannot say whose answer landed.
        self.gateway.results = [UNKNOWN]
        self.gateway.looks = [PROMPT_GONE]
        self.report_after_act("local-one", "request-a", "submitted")
        self.assertEqual(self.answer("/s 1 Use main").text, NOT_CONFIRMED_ANSWER)

    def test_after_a_lost_answer_a_report_of_another_ending_says_so(self):
        self.gateway.results = [UNKNOWN]
        self.gateway.looks = [PROMPT_GONE]
        self.report_after_act("local-one", "request-a", "timed_out")
        self.assertEqual(self.answer("/s 1 Use main").text, session_text.ENDED_TIMED_OUT_TEXT)

    def test_a_second_lost_answer_is_not_confirmed_and_says_it_went_twice(self):
        self.gateway.results = [UNKNOWN, UNKNOWN]
        self.gateway.looks = [STILL_OPEN]
        reply = self.answer("/s 1 Use main")
        self.assertEqual(reply.text, "Your answer to question 1 was sent twice, but the session did not confirm it. "
                                     "Check the session at the Mac.")
        self.assertEqual(self.gateway.methods(), ["act", "look", "act"])

    def test_already_resolved_after_a_lost_answer_is_not_confirmed_never_not_open(self):
        # The first answer may be the one that landed, so the not-open line would be wrong.
        self.gateway.results = [UNKNOWN, ALREADY_RESOLVED]
        self.gateway.looks = [STILL_OPEN]
        reply = self.answer("/s 1 Use main")
        self.assertEqual(reply.text, "Your answer to question 1 was sent twice, but the session did not confirm it. "
                                     "Check the session at the Mac.")
        self.assertEqual(self.gateway.methods(), ["act", "look", "act"])

    def test_hermes_answering_already_resolved_is_the_not_open_line_or_the_other_ending(self):
        self.gateway.result = ALREADY_RESOLVED
        self.assertEqual(self.answer("/s 1 Use main").text, session_text.PROMPT_NOT_OPEN_TEXT)
        self.report_after_act("local-one", "request-a", "timeout")
        self.assertEqual(self.answer("/s 1 Use main").text, session_text.ENDED_TIMED_OUT_TEXT)

    def test_nothing_sent_past_the_attach_needs_no_confirmation(self):
        for result, line in ((ActionResult(Outcome.NOT_OPEN), session_text.PROMPT_NOT_OPEN_TEXT),
                             (ActionResult(Outcome.AT_THE_MAC), session_text.APPROVE_AT_THE_MAC_TEXT)):
            with self.subTest(result=result.outcome):
                self.gateway.log.clear()
                self.gateway.result = result
                self.assertEqual(self.answer("/s 2 yes").text, line)
                self.assertEqual(self.gateway.methods(), ["act"])


class BatchSavedTest(ConfirmationHarness):
    def open_batch(self):
        questions = [SimpleNamespace(prompt_id="srq-0123456789ab", text=text, choices=(), question_id=qid,
                                     multi_select=False)
                     for qid, text in (("q0", "Which branch?"), ("q1", "Which file?"), ("q2", "Tests first?"))]
        return self.board.open_prompts("local-one", "request-c", QUESTION, questions)

    def test_one_question_of_several_saved_says_saved_and_names_what_still_waits(self):
        self.open_batch()
        self.gateway.result = ActionResult(Outcome.TAKEN, answer="ok", remaining=("q1", "q2"), saved=True)
        reply = self.answer("/s 3 main")
        self.assertEqual((reply.text, reply.outcome),
                         ("Saved: your answer to question 3. The session still waits on questions 4 and 5.", "saved"))
        self.assertEqual(self.gateway.methods(), ["act"])

    def test_a_saved_answer_names_one_question_or_three(self):
        self.open_batch()
        self.gateway.result = ActionResult(Outcome.TAKEN, answer="ok", remaining=("q0",), saved=True)
        self.assertEqual(self.answer("/s 5 yes").text,
                         "Saved: your answer to question 5. The session still waits on question 3.")
        self.assertEqual(session_text.waiting_names((6, 7, 8)), "questions 6, 7 and 8")

    def test_a_lock_the_fresh_attach_does_not_show_saved_is_not_confirmed(self):
        self.open_batch()
        self.gateway.result = ActionResult(Outcome.TAKEN, answer="ok", remaining=("q1",), saved=False)
        self.assertEqual(self.answer("/s 3 main").text,
                         "Your answer to question 3 was sent, but the session did not confirm it. "
                         "Check the session at the Mac.")

    def test_the_answer_that_completes_the_batch_is_done_once_the_session_reports_it(self):
        self.open_batch()
        self.gateway.result = ActionResult(Outcome.TAKEN, answer="ok", remaining=())
        self.report_after_act("local-one", "request-c", "submitted")
        self.assertEqual(self.answer("/s 5 yes").text, "Done: answered.")


if __name__ == "__main__":
    unittest.main()
