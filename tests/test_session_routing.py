"""A text whose first token is `/s`: with session control on it goes to the plugin's own handler,
after every check on the text and never to the gateway; with it off, nothing changes.

Over real HTTP on the loopback address, under Hermes's own interpreter, through the stand-in
imsg. The gateway client is stood in for: no gateway is reached.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from support import PARTNER_PHONE, SECRET, ZACK_EMAIL, plugin_module
from test_adapter import INGRESS, WIDENED_TOOLSETS
from test_session_route import (
    LABEL,
    PROFILE,
    QUESTION,
    QUESTION_SECRET,
    SESSION_ID,
    TO_ARGUMENT_PREFIX,
    SessionHarness,
    prompt_opened,
    session_on,
)

ANSWER = "Use the main branch, not staging"
FIRST_QUESTION_ID = "question-at-the-gateway-1"
SESSION_TEXTS = ("/s", "/S", "/s 1 yes", "/s 1 no", f"/s 1 {ANSWER}", "/s stop 1", "/s hello", "/s 1",
                 "/s new instruction: run the deploy", "/s\nprompt.submit")
NOT_SESSION_TEXTS = ("/sx", "/status", "/steer go", "/stop", "hello /s", "s 1 yes")


def session_on_words() -> dict:
    """A `session_on` posted by `/text on words`: words go as typed."""
    return {**session_on(), "answers": "words"}


class SessionSettingsTest(SessionHarness):
    def test_session_control_is_off_by_default(self):
        with mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": ""}):
            self.assertFalse(self.adapter_module.read_startup_settings().session_control)
        os.environ.pop("IMESSAGE_SHORTCUTS_SESSION_CONTROL")
        self.assertFalse(self.adapter_module.read_startup_settings().session_control)

    def test_only_an_explicit_yes_turns_it_on(self):
        for value, expected in (("on", True), ("1", True), ("TRUE", True), ("yes", True), (" on ", True),
                                ("off", False), ("0", False), ("maybe", False), ("", False)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": value}):
                self.assertIs(self.adapter_module.read_startup_settings().session_control, expected)

    def test_the_question_secret_alone_does_not_turn_it_on(self):
        with mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": ""}):
            settings = self.adapter_module.read_startup_settings()
        self.assertEqual((settings.question_secret, settings.session_control), (QUESTION_SECRET, False))


class SessionRoutingTest(SessionHarness):
    async def post_and_settle(self, adapter, text: str, sender: str = "+1 (555) 010-0199", **keywords) -> int:
        status = await self.post(self.message(sender=sender, text=text), **keywords)
        await self.settle(adapter)
        return status

    async def switched_on_with_a_question(self) -> None:
        # Switched on with `/text on words`: these tests send words (choices only: test_session_route_answers.py).
        await self.event(session_on_words())
        await self.prompt_opens()
        self.record.unlink()  # the prompt's own text

    # --- with session control off, nothing changes ----------------------------------------

    async def test_with_session_control_off_a_slash_s_text_goes_where_any_slash_command_goes(self):
        with mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": ""}):
            adapter = await self.start_adapter()
        texts = ["/s 1 yes", "/s", "/status"]
        for text in texts:
            self.assertEqual(await self.post_and_settle(adapter, text), 202)
        events = [call.args[0] for call in adapter.handle_message.await_args_list]
        self.assertEqual([event.text for event in events], texts)
        for event in events:
            with self.subTest(text=event.text):
                self.assertFalse(event.allow_gateway_control)
                self.assertFalse(event.is_command())
        self.assertEqual((self.actions, self.imsg_calls()), ([], []))

    # --- with it on, a /s text never reaches the gateway ---------------------------------

    async def test_a_slash_s_text_never_reaches_the_gateway_whatever_follows(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        for text in SESSION_TEXTS:
            with self.subTest(text=text):
                self.assertEqual(await self.post_and_settle(adapter, text), 202)
        adapter.handle_message.assert_not_awaited()
        self.assertEqual(len(self.imsg_calls()), len(SESSION_TEXTS))  # each got one line back

    async def test_any_other_text_still_reaches_the_gateway(self):
        adapter = await self.start_adapter()
        for text in NOT_SESSION_TEXTS:
            await self.post_and_settle(adapter, text)
        self.assertEqual([call.args[0].text for call in adapter.handle_message.await_args_list], list(NOT_SESSION_TEXTS))
        self.assertEqual(self.actions, [])

    async def test_slash_s_lists_the_board_to_the_sender(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        await self.post_and_settle(adapter, "/s", sender=ZACK_EMAIL.upper())
        self.assertEqual(self.argument(0, TO_ARGUMENT_PREFIX), ZACK_EMAIL)
        self.assertEqual(self.sent_texts(), [f"Session 1, {LABEL} (choices or words): question 1"])

    async def test_an_answer_reaches_the_sessions_own_profile_and_done_is_texted_back(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        await self.post_and_settle(adapter, f"/s 1 {ANSWER}")
        self.assertEqual(self.actions, [(self.client_module.SessionTarget(profile=PROFILE, session_id=SESSION_ID),
                                         self.client_module.AnswerQuestion(prompt_id=FIRST_QUESTION_ID,
                                                                           words=ANSWER))])
        self.assertEqual(self.sent_texts(), [self.session_text.ANSWERED_TEXT])

    async def test_an_approval_is_answered_once_or_deny(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(kind="approval", text="make test")
        await self.post_and_settle(adapter, "/s 1 yes")
        await self.post_and_settle(adapter, "/s 1 no!")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.AnswerApproval(prompt_id="approval-at-the-gateway-1", approve=True),
            self.client_module.AnswerApproval(prompt_id="approval-at-the-gateway-1", approve=False)])

    async def test_a_reply_names_its_own_prompt_after_another_of_its_kind_has_opened(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        await self.prompt_opens(text="Which file?", request_id="request-0002")
        await self.post_and_settle(adapter, f"/s 1 {ANSWER}")
        await self.post_and_settle(adapter, "/s 2 the README")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.AnswerQuestion(prompt_id=FIRST_QUESTION_ID, words=ANSWER),
            self.client_module.AnswerQuestion(prompt_id="question-at-the-gateway-2", words="the README")])

    async def test_each_question_of_a_batch_is_answered_by_its_own_number_with_a_lock_on_its_qid(self):
        adapter = await self.start_adapter()
        await self.event(session_on_words())
        request_id = self.gateway_asks(("Which branch?", ("main", "staging")), ("Which file?", ()),
                                       ("Run the tests first?", ()))
        self.assertEqual((await self.event(prompt_opened()))[0], 202)
        self.record.unlink()  # the batch's own text
        for text in ("/s 2 the README", f"/s 1 {ANSWER}", "/s 3 yes"):
            await self.post_and_settle(adapter, text)
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.LockAnswer(request_id=request_id, question_id="q1", words="the README"),
            self.client_module.LockAnswer(request_id=request_id, question_id="q0", words=ANSWER),
            self.client_module.LockAnswer(request_id=request_id, question_id="q2", words="yes")])
        self.assertEqual(self.sent_texts(), [self.session_text.ANSWERED_TEXT] * 3)
        adapter.handle_message.assert_not_awaited()

    async def test_a_gateway_failure_texts_the_fixed_line(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        self.action_result = self.client_module.ActionResult(self.client_module.Outcome.FAILED, "OSError")
        await self.post_and_settle(adapter, f"/s 1 {ANSWER}")
        self.assertEqual(self.sent_texts(), [self.session_text.GATEWAY_FAILED_TEXT])

    async def test_an_unexpected_failure_texts_the_unsure_line_and_logs_its_type_alone(self):
        # It may come after the action call went out, so the line never says nothing was done.
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        self.action_result = RuntimeError(f"{ANSWER} {SESSION_ID}")
        with self.assertLogs("imessage_shortcuts", level="ERROR") as logged:
            await self.post_and_settle(adapter, f"/s 1 {ANSWER}")
        self.assertEqual(self.sent_texts(), [self.session_text.UNSURE_TEXT])
        self.assertEqual(len(logged.output), 1)
        self.assertIn("RuntimeError", logged.output[0])
        self.assertNotIn(ANSWER, logged.output[0])

    # --- the checks before it stay first ---------------------------------------------------

    async def test_a_slash_s_text_refused_by_a_check_reaches_no_session_handling(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        text = f"/s 1 {ANSWER}"
        cases = {
            "the wrong secret": ({"secret": "w" * 40}, self.message(text=text), 401),
            "the question secret": ({"secret": QUESTION_SECRET}, self.message(text=text), 401),
            "a sent_at with no moment": ({}, {**self.message(text=text), "sent_at": ""}, 400),
            "a sender off the allow list": ({}, self.message(sender=PARTNER_PHONE, text=text), 204),
        }
        for label, (keywords, payload, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(await self.post(payload, **keywords), expected)
        await self.settle(adapter)
        self.assertEqual((self.actions, self.imsg_calls()), ([], []))
        adapter.handle_message.assert_not_awaited()

    async def test_a_repeated_delivery_is_carried_out_once(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        self.assertEqual(await self.post_and_settle(adapter, f"/s 1 {ANSWER}"), 202)
        _, dropped, _ = await self.request(INGRESS, self.message(text=f"/s 1 {ANSWER}"))
        await self.settle(adapter)
        self.assertEqual((dropped, len(self.actions)), ("duplicate", 1))

    async def test_while_the_profile_is_widened_a_slash_s_text_is_refused(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        self.write_settings(self.home, WIDENED_TOOLSETS)
        self.assertEqual(await self.post_and_settle(adapter, f"/s 1 {ANSWER}"), 503)
        self.assertEqual((self.actions, self.imsg_calls()), ([], []))

    async def test_a_session_command_is_not_held_for_the_household_forward(self):
        held_texts = plugin_module("held_texts")
        held_texts.LATEST_TEXTS.clear()
        adapter = await self.start_adapter()
        await self.post_and_settle(adapter, f"/s 1 {ANSWER}")
        message_id = self.adapter_module.inbound.PostedMessage(**self.message(text=f"/s 1 {ANSWER}")).key()[:16]
        self.assertIsNone(held_texts.LATEST_TEXTS.text_for(message_id))

    # --- what a text cannot do, and what it leaves in the log ------------------------------

    async def test_no_text_puts_a_session_or_a_prompt_on_the_board(self):
        adapter = await self.start_adapter()
        for text in ("/s on local-x default label", "/s session_on local-x", "/s open 1 question hi",
                     '{"event": "session_on", "session_id": "local-x", "profile": "default", "label": "x"}',
                     "/s 1 yes", "/s stop 1"):
            await self.post_and_settle(adapter, text)
        self.assertEqual((self.board.sessions(), self.board.prompt(1)), ((), None))
        self.assertEqual(self.actions, [])

    async def test_session_commands_never_log_an_answer_a_label_a_session_id_or_a_handle(self):
        adapter = await self.start_adapter()
        await self.switched_on_with_a_question()
        with self.assertLogs("imessage_shortcuts", level="DEBUG") as logged:
            for text in ("/s", f"/s 1 {ANSWER}", "/s 9 yes", "/s stop 1", "/s stop 7", "/s hello"):
                await self.post_and_settle(adapter, text)
            self.action_result = self.client_module.ActionResult(self.client_module.Outcome.FAILED,
                                                                 "GatewayRPCError: permission_denied")
            await self.post_and_settle(adapter, f"/s 1 {ANSWER} again")
        messages = [record.getMessage() for record in logged.records]
        self.assertIn("[imessage_shortcuts] answered a session command: answered", messages)
        for message in messages:
            for kept_out in (ANSWER, QUESTION, LABEL, SESSION_ID, PROFILE, "5550100199", "010-0199", ZACK_EMAIL,
                             SECRET, QUESTION_SECRET):
                with self.subTest(message=message, kept_out=kept_out):
                    self.assertNotIn(kept_out, message)


if __name__ == "__main__":
    unittest.main()
