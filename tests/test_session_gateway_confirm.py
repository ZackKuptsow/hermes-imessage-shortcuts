"""What the gateway client reports after an action, for a reply built only from what was confirmed.

Whether any action call went out, Hermes's own answer to it, and what a look at the session
showed: a look alone (`look`), the turn a stop interrupted ending, and a batch answer saved.
The gateway's discovery and client are stood in for (`FakeGateway`); no gateway is reached.
"""

from __future__ import annotations

import unittest

from support import plugin_module
from test_session_gateway_client import (
    ANSWER,
    BATCH_ID,
    GENERATION,
    SESSION_ID,
    TARGET,
    FakeGateway,
    FakeRpcError,
    approval,
    clarify,
    clarify_request,
)

client_module = plugin_module("gateway_session_client")
Outcome = client_module.Outcome

RUNNING_TURN = {"admission_id": "admission-1", "status": "started", "text": "the words he typed at the Mac"}
QUEUED_TURN = {"admission_id": "admission-2", "status": "queued", "text": "queued words"}
NEXT_TURN = {"admission_id": "admission-3", "status": "started", "text": "the next turn's words"}


def answer_question(prompt_id: str = "clarify-1") -> object:
    return client_module.AnswerQuestion(prompt_id=prompt_id, words=ANSWER)


class WhatAnActionReportsTest(unittest.TestCase):
    def act(self, gateway: FakeGateway, action, stop_wait_delays: tuple[float, ...] = ()):
        return gateway.client(stop_wait_delays=stop_wait_delays).act(TARGET, action)

    def test_an_answer_hermes_resolved_is_taken_with_its_answer_word(self):
        result = self.act(FakeGateway([clarify()]), answer_question())
        self.assertEqual((result.outcome, result.answer, result.call_went_out), (Outcome.TAKEN, "resolved", True))

    def test_an_answer_hermes_found_already_resolved_is_refused_with_its_word(self):
        for action, prompts in ((answer_question(), [clarify()]),
                                (client_module.AnswerApproval(prompt_id="approval-1", approve=False), [approval()])):
            with self.subTest(action=type(action).__name__):
                result = self.act(FakeGateway(prompts, respond_status="already_resolved"), action)
                self.assertEqual((result.outcome, result.answer, result.call_went_out),
                                 (Outcome.REFUSED, "already_resolved", True))

    def test_an_answer_word_outside_the_bounded_shape_reads_unknown(self):
        for status in ("Resolved", "resolved now", "x" * 41, 7, None):
            with self.subTest(status=status):
                result = self.act(FakeGateway([clarify()], respond_status=status), answer_question())
                self.assertEqual((result.outcome, result.answer), (Outcome.REFUSED, "unknown"))

    def test_an_answer_that_is_no_object_leaves_the_state_unknown(self):
        gateway = FakeGateway([clarify()])
        gateway.answers["clarify.respond"] = "resolved"
        self.assertEqual(self.act(gateway, answer_question()).outcome, Outcome.UNKNOWN)

    def test_a_failure_before_the_action_call_went_out_is_failed(self):
        found, lost, refused = FakeGateway([clarify()]), FakeGateway([clarify()]), FakeGateway([clarify()])
        found.find_raises = OSError("no socket")
        lost.connect_raises = OSError("refused")
        refused.raise_on["session.resume"] = FakeRpcError("permission_denied")
        for gateway in (found, lost, refused):
            with self.subTest(reason=gateway):
                result = self.act(gateway, answer_question())
                self.assertEqual((result.outcome, result.call_went_out), (Outcome.FAILED, False))

    def test_a_failure_once_the_action_call_went_out_leaves_the_state_unknown(self):
        cases = {
            "clarify.respond": ([clarify()], [], answer_question()),
            "approval.respond": ([approval()], [], client_module.AnswerApproval(prompt_id="approval-1", approve=True)),
            "clarify.lock": ([], [clarify_request()], client_module.LockAnswer(request_id=BATCH_ID, question_id="q0",
                                                                                words=ANSWER)),
            "session.interrupt": ([], [], client_module.StopTurn()),
        }
        for method, (prompts, requests, action) in cases.items():
            for error in (TimeoutError(), OSError("connection reset"), FakeRpcError("internal")):
                with self.subTest(method=method, error=type(error).__name__):
                    gateway = FakeGateway(prompts, open_requests=requests)
                    gateway.raise_on[method] = error
                    result = self.act(gateway, action)
                    self.assertEqual((result.outcome, result.call_went_out), (Outcome.UNKNOWN, True))
                    self.assertEqual(gateway.methods()[-1], method)

    def test_nothing_sent_past_the_attach_is_no_call_that_went_out(self):
        for gateway, action in ((FakeGateway([]), answer_question()),
                                (FakeGateway([{**approval(), "choices": ["once", "deny"]}]),
                                 client_module.AnswerApproval(prompt_id="approval-1", approve=True)),
                                (FakeGateway([], running=False), client_module.StopTurn())):
            with self.subTest(action=type(action).__name__):
                result = self.act(gateway, action)
                self.assertFalse(result.call_went_out)
                self.assertEqual(gateway.methods(), ["session.resume"])


class LookTest(unittest.TestCase):
    def look(self, gateway: FakeGateway):
        return gateway.client().look(TARGET)

    def test_a_look_attaches_once_and_reports_what_is_open_and_whether_a_turn_runs(self):
        gateway = FakeGateway([clarify("clarify-7"), approval("approval-8")], open_requests=[clarify_request()])
        gateway.answers["session.resume"]["pending"] = [RUNNING_TURN, QUEUED_TURN]
        look = self.look(gateway)
        self.assertEqual(look, client_module.SessionLook(
            reached=True, running=True, generation=GENERATION + 1, turn=("admission-1",),
            open_ids=frozenset({"clarify-7", "approval-8", BATCH_ID})))
        self.assertEqual(gateway.calls, [("session.resume", {"session_id": SESSION_ID, "omit_messages": True})])

    def test_a_look_never_keeps_a_turns_words(self):
        gateway = FakeGateway([])
        gateway.answers["session.resume"]["pending"] = [RUNNING_TURN]
        self.assertNotIn(RUNNING_TURN["text"], repr(self.look(gateway)))

    def test_a_look_at_an_idle_session_or_one_whose_state_is_unreadable(self):
        idle = FakeGateway([], running=False)
        self.assertEqual((self.look(idle).running, self.look(idle).turn), (False, ()))
        for running in ("true", 1, None):
            with self.subTest(running=running):
                self.assertIsNone(self.look(FakeGateway([], running=running)).running)

    def test_a_look_that_cannot_attach_reports_it_was_not_reached(self):
        gateway = FakeGateway([clarify()])
        gateway.raise_on["session.resume"] = FakeRpcError("not_found")
        self.assertEqual(self.look(gateway), client_module.SessionLook(reached=False, reason="FakeRpcError: not_found"))
        found = FakeGateway([clarify()])
        found.find_raises = ValueError("not a profile")
        self.assertEqual(self.look(found).reached, False)


class StopTest(unittest.TestCase):
    def stop(self, gateway: FakeGateway, action=None, delays: tuple[float, ...] = ()):
        return gateway.client(stop_wait_delays=delays).act(TARGET, action or client_module.StopTurn())

    def test_no_interrupt_is_sent_to_a_session_with_no_running_turn(self):
        gateway = FakeGateway([], running=False)
        self.assertEqual(self.stop(gateway).outcome, Outcome.NOTHING_TO_STOP)
        self.assertEqual(gateway.methods(), ["session.resume"])

    def test_no_interrupt_is_sent_when_the_attach_does_not_say_whether_a_turn_runs(self):
        for running in (None, "yes", 1):
            with self.subTest(running=running):
                gateway = FakeGateway([], running=running)
                result = self.stop(gateway)
                self.assertEqual((result.outcome, result.reason, result.call_went_out),
                                 (Outcome.FAILED, "no_running_state", False))
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_the_interrupts_own_answer_is_read(self):
        cases = {
            "the gateway's handle, same generation": ({"execution_generation": GENERATION + 1}, Outcome.TAKEN),
            "the gateway's handle, another generation": ({"execution_generation": GENERATION + 2}, Outcome.REFUSED),
            "interrupted": ({"status": "interrupted"}, Outcome.TAKEN),
            "not_interrupted": ({"status": "not_interrupted", "interrupted": False}, Outcome.REFUSED),
            "an answer with neither": ({"execution_state": "idle"}, Outcome.REFUSED),
        }
        for label, (answer, outcome) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway([])
                gateway.answers["session.interrupt"] = answer
                self.assertEqual(self.stop(gateway).outcome, outcome)

    def test_a_refused_interrupt_is_not_followed_by_a_wait_for_the_turn_to_end(self):
        gateway = FakeGateway([])
        gateway.answers["session.interrupt"] = {"status": "not_interrupted"}
        result = self.stop(gateway, delays=(0, 0))
        self.assertEqual((result.answer, result.ended), ("not_interrupted", False))
        self.assertEqual(gateway.methods(), ["session.resume", "session.interrupt"])

    def test_the_stop_is_confirmed_by_later_attaches_showing_the_turn_ended(self):
        gateway = FakeGateway([])
        gateway.answers["session.resume"]["pending"] = [RUNNING_TURN]
        gateway.resume_changes_in_turn = [{}, {}, {"running": False, "pending": []}]
        result = self.stop(gateway, delays=(0, 0, 0, 0))
        self.assertEqual((result.outcome, result.ended, result.generation, result.turn),
                         (Outcome.TAKEN, True, GENERATION + 1, ("admission-1",)))
        self.assertEqual(gateway.methods(), ["session.resume", "session.interrupt", "session.resume", "session.resume"])
        self.assertEqual(gateway.calls[1], ("session.interrupt", {"session_id": SESSION_ID,
                                                                  "execution_generation": GENERATION + 1}))

    def test_another_turn_starting_counts_as_the_stopped_turn_ending(self):
        gateway = FakeGateway([])
        gateway.answers["session.resume"]["pending"] = [RUNNING_TURN]
        gateway.resume_changes_in_turn = [{}, {"pending": [NEXT_TURN]}]
        self.assertTrue(self.stop(gateway, delays=(0, 0, 0)).ended)

    def test_a_turn_still_running_after_the_bounded_wait_is_not_confirmed_ended(self):
        gateway = FakeGateway([])
        gateway.answers["session.resume"]["pending"] = [RUNNING_TURN]
        result = self.stop(gateway, delays=(0, 0, 0))
        self.assertEqual((result.outcome, result.ended), (Outcome.TAKEN, False))
        self.assertEqual(gateway.methods(), ["session.resume", "session.interrupt"] + ["session.resume"] * 3)

    def test_a_look_that_fails_after_the_interrupt_leaves_the_stop_taken_but_unconfirmed(self):
        gateway = FakeGateway([])
        original = gateway.rpc

        async def failing_later(method, **params):
            if method == "session.resume" and gateway.methods().count("session.resume") >= 1:
                gateway.calls.append((method, params))
                raise OSError("connection reset")
            return await original(method, **params)
        gateway.rpc = failing_later
        result = self.stop(gateway, delays=(0, 0))
        self.assertEqual((result.outcome, result.ended), (Outcome.TAKEN, False))

    def test_a_retry_reaches_only_the_turn_it_names(self):
        named = client_module.StopTurn(generation=GENERATION + 1, turn=("admission-1",))
        cases = {
            "another generation": ({"execution_generation": GENERATION + 2, "pending": [RUNNING_TURN]}, False),
            "another turn": ({"pending": [NEXT_TURN]}, False),
            "no turn running": ({"running": False, "pending": []}, False),
            "the same turn": ({"pending": [RUNNING_TURN]}, True),
        }
        for label, (snapshot, interrupted) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway([])
                gateway.answers["session.resume"].update(snapshot)
                result = self.stop(gateway, named)
                self.assertEqual("session.interrupt" in gateway.methods(), interrupted)
                if not interrupted:
                    self.assertEqual((result.outcome, result.call_went_out), (Outcome.MOVED_ON, False))

    def test_the_wait_for_the_turn_to_end_is_seven_pauses_over_ten_seconds(self):
        self.assertEqual(len(client_module.STOP_WAIT_DELAYS), 7)
        self.assertAlmostEqual(sum(client_module.STOP_WAIT_DELAYS), 10.0)
        self.assertEqual(client_module.DEFAULT_CLIENT._stop_wait_delays, client_module.STOP_WAIT_DELAYS)


class LockSavedTest(unittest.TestCase):
    def lock(self, gateway: FakeGateway, question_id: str = "q1", words: str = ANSWER):
        return gateway.client().act(TARGET, client_module.LockAnswer(request_id=BATCH_ID, question_id=question_id,
                                                                     words=words))

    def two_questions(self) -> dict:
        return clarify_request(BATCH_ID, ("Which branch?", []), ("Which file?", []))

    def saved(self, answers: dict) -> dict:
        request = self.two_questions()
        return {**request, "params": {**request["params"], "answers": answers}}

    def test_a_lock_that_leaves_questions_waiting_names_them_and_a_fresh_attach_shows_it_saved(self):
        gateway = FakeGateway([], open_requests=[self.two_questions()])
        gateway.answers["clarify.lock"] = {"status": "ok", "remaining": ["q0"]}
        gateway.requests_in_turn = [[self.two_questions()], [self.saved({"q1": ANSWER})]]
        result = self.lock(gateway)
        self.assertEqual((result.outcome, result.answer, result.remaining, result.saved),
                         (Outcome.TAKEN, "ok", ("q0",), True))
        self.assertEqual(gateway.methods(), ["session.resume", "clarify.lock", "session.resume"])

    def test_a_fresh_attach_that_shows_another_answer_or_no_request_is_not_saved(self):
        for label, requests in (("another answer", [self.saved({"q1": "NOTES.md"})]), ("no request", []),
                                ("no answers", [self.two_questions()])):
            with self.subTest(label):
                gateway = FakeGateway([], open_requests=[self.two_questions()])
                gateway.answers["clarify.lock"] = {"status": "ok", "remaining": ["q0"]}
                gateway.requests_in_turn = [[self.two_questions()], requests]
                self.assertEqual(self.lock(gateway).saved, False)

    def test_the_lock_that_completes_the_batch_leaves_nothing_waiting(self):
        gateway = FakeGateway([], open_requests=[self.two_questions()])
        gateway.requests_in_turn = [[self.two_questions()], []]
        result = self.lock(gateway, question_id="q0")
        self.assertEqual((result.outcome, result.remaining, result.saved), (Outcome.TAKEN, (), False))

    def test_a_remaining_list_that_is_no_list_of_ids_names_nothing(self):
        for remaining in (None, "q0", [0, "q0"]):
            with self.subTest(remaining=remaining):
                gateway = FakeGateway([], open_requests=[self.two_questions()])
                gateway.answers["clarify.lock"] = {"status": "ok", "remaining": remaining}
                self.assertEqual(self.lock(gateway).remaining, ())

    def test_an_expired_lock_is_refused_with_its_word(self):
        gateway = FakeGateway([], open_requests=[self.two_questions()])
        gateway.answers["clarify.lock"] = {"status": "expired"}
        result = self.lock(gateway)
        self.assertEqual((result.outcome, result.answer), (Outcome.REFUSED, "expired"))


if __name__ == "__main__":
    unittest.main()
