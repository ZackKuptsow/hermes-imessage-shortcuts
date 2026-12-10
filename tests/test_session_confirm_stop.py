"""A stop's reply is composed only from what was confirmed, and a prompt or session is acted on once at a time.

Stop: Hermes's answer to the interrupt, and a later attach showing the turn no longer
running; no interrupt for a session with no running turn; a retry only for the same turn.
The gateway calls are stood in for (`RecordingCalls`); the board is real.
"""

from __future__ import annotations

import asyncio
import threading
import unittest

from session_stand_ins import FAST, RecordingCalls
from support import plugin_module
from test_session_confirm import FAILED, UNKNOWN, ConfirmationHarness

client_module = plugin_module("gateway_session_client")
session_control = plugin_module("session_control")
session_text = plugin_module("session_text")

Outcome = client_module.Outcome
ActionResult = client_module.ActionResult
TURN = ("admission-1",)
STOP_TAKEN_ENDED = ActionResult(Outcome.TAKEN, answer="handle", generation=5, turn=TURN, ended=True)
STOP_LOST = ActionResult(Outcome.UNKNOWN, "TimeoutError", generation=5, turn=TURN)
SAME_TURN = client_module.SessionLook(reached=True, running=True, generation=5, turn=TURN)
NOT_CONFIRMED_STOP = "A stop for session 2 was sent, but the session did not confirm it. Check the session at the Mac."


class StopConfirmationTest(ConfirmationHarness):
    def test_a_stop_hermes_took_and_a_later_attach_saw_end_is_done(self):
        self.gateway.result = STOP_TAKEN_ENDED
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), ("Done: stopped.", "stopped"))
        self.assertEqual(self.gateway.calls, [(client_module.SessionTarget(profile="coder", session_id="local-two"),
                                               client_module.StopTurn())])

    def test_a_stop_taken_whose_turn_did_not_end_in_the_wait_is_not_confirmed(self):
        self.gateway.result = ActionResult(Outcome.TAKEN, answer="handle", generation=5, turn=TURN, ended=False)
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), (NOT_CONFIRMED_STOP, "not_confirmed"))

    def test_a_session_with_no_running_turn_has_nothing_to_stop(self):
        self.gateway.result = ActionResult(Outcome.NOTHING_TO_STOP, generation=5)
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), (session_text.NOTHING_TO_STOP_TEXT, "nothing_to_stop"))
        self.assertEqual(session_text.NOTHING_TO_STOP_TEXT, "That session has no running turn, so nothing was stopped.")

    def test_a_stop_hermes_did_not_take_says_so(self):
        self.gateway.result = ActionResult(Outcome.REFUSED, answer="not_interrupted", generation=5, turn=TURN)
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), (session_text.STOP_NOT_TAKEN_TEXT, "stop_not_taken"))
        self.assertEqual(session_text.STOP_NOT_TAKEN_TEXT, "That session did not take the stop, so nothing was stopped.")

    def test_a_stop_that_never_reached_the_gateway_is_tried_three_times(self):
        self.gateway.results = [FAILED]
        self.assertEqual(self.answer("/s stop 2").text, session_text.GATEWAY_FAILED_TEXT)
        self.assertEqual(self.gateway.methods(), ["act"] * 3)

    def test_a_session_reached_that_does_not_say_what_it_runs_is_never_called_unreachable(self):
        # The gateway answered the attach: the line may say nothing was stopped, never that it was not reached.
        for reason in (client_module.NO_RUNNING_STATE, client_module.NO_EXECUTION_GENERATION):
            with self.subTest(reason):
                self.gateway.results = [ActionResult(Outcome.FAILED, reason)]
                reply = self.answer("/s stop 2")
                self.assertEqual((reply.text, reply.outcome), (session_text.STATE_NOT_READ_TEXT, "state_not_read"))
        self.assertEqual(session_text.STATE_NOT_READ_TEXT,
                         "That session did not show whether a turn is running, so nothing was stopped.")

    def test_a_lost_stop_is_sent_again_only_to_the_same_turn_after_a_fresh_look(self):
        self.gateway.results = [STOP_LOST, STOP_TAKEN_ENDED]
        self.gateway.looks = [SAME_TURN]
        reply = self.answer("/s stop 2")
        self.assertEqual((reply.text, reply.outcome), ("Done after a retry: stopped.", "stopped_after_retry"))
        self.assertEqual(self.gateway.methods(), ["act", "look", "act"])
        self.assertEqual(self.gateway.calls[1][1], client_module.StopTurn(generation=5, turn=TURN))

    def test_a_lost_stop_is_never_sent_to_another_turn_or_generation(self):
        cases = {
            "another generation": client_module.SessionLook(reached=True, running=True, generation=6, turn=TURN),
            "another turn": client_module.SessionLook(reached=True, running=True, generation=5, turn=("admission-2",)),
            "no running turn": client_module.SessionLook(reached=True, running=False, generation=5),
            "no look": client_module.SessionLook(reached=False, reason="OSError"),
        }
        for label, look in cases.items():
            with self.subTest(label):
                self.gateway = RecordingCalls(results=[STOP_LOST], looks=[look])
                reply = self.answer("/s stop 2")
                self.assertEqual((reply.text, reply.outcome), (NOT_CONFIRMED_STOP, "not_confirmed"))
                self.assertEqual(self.gateway.methods(), ["act", "look"])

    def test_a_retried_stop_that_finds_the_session_moved_on_is_not_confirmed(self):
        self.gateway.results = [STOP_LOST, ActionResult(Outcome.MOVED_ON, generation=6)]
        self.gateway.looks = [SAME_TURN]
        self.assertEqual(self.answer("/s stop 2").text, NOT_CONFIRMED_STOP)

    def test_a_retried_stop_lost_again_says_it_went_twice(self):
        self.gateway.results = [STOP_LOST, STOP_LOST]
        self.gateway.looks = [SAME_TURN]
        self.assertEqual(self.answer("/s stop 2").text,
                         "A stop for session 2 was sent twice, but the session did not confirm it. "
                         "Check the session at the Mac.")


class OneAtATimeTest(ConfirmationHarness):
    def run_two_at_once(self, first: str, second: str):
        """Send *first*, and *second* while the first's action call is still out; both replies."""
        release, started = threading.Event(), threading.Event()
        gateway = self.gateway

        def slow_act(target, action):
            if not started.is_set():  # only the first text's call is held out
                started.set()
                release.wait(5)
            return gateway.act(target, action)

        calls = session_control.session_confirm.SessionCalls(act=slow_act, look=gateway.look)

        async def scenario():
            first_task = asyncio.create_task(session_control.answer_session_text(first, self.board, calls,
                                                                                 self.reports, timing=FAST))
            await asyncio.to_thread(started.wait, 5)
            second_reply = await session_control.answer_session_text(second, self.board, calls, self.reports,
                                                                     timing=FAST)
            release.set()
            return await first_task, second_reply
        return asyncio.run(scenario())

    def test_a_second_text_for_a_prompt_being_answered_is_refused(self):
        first, second = self.run_two_at_once("/s 1 Use main", "/s 1 Use staging")
        self.assertEqual(first.text, "Done: answered.")
        self.assertEqual((second.text, second.outcome), (session_text.PROMPT_IN_FLIGHT_TEXT, "in_flight"))
        self.assertEqual(len(self.gateway.calls), 1)

    def test_a_second_stop_for_a_session_being_stopped_is_refused(self):
        self.gateway.result = STOP_TAKEN_ENDED
        first, second = self.run_two_at_once("/s stop 2", "/s stop 2")
        self.assertEqual((first.text, second.text), ("Done: stopped.", session_text.STOP_IN_FLIGHT_TEXT))
        self.assertEqual(len(self.gateway.calls), 1)

    def test_texts_for_other_prompts_go_ahead_and_the_prompt_is_free_once_answered(self):
        first, second = self.run_two_at_once("/s 1 Use main", "/s 2 no")
        self.assertEqual((first.text, second.text), ("Done: answered.", "Done: denied."))
        self.assertEqual(self.answer("/s 1 Use staging").text, "Done: answered.")
        self.assertEqual(session_control.IN_FLIGHT, set())

    def test_a_prompt_is_freed_even_when_its_action_raises(self):
        self.gateway.result = RuntimeError("unexpected")
        with self.assertRaises(RuntimeError):
            self.answer("/s 1 Use main")
        self.assertEqual(session_control.IN_FLIGHT, set())


if __name__ == "__main__":
    unittest.main()
