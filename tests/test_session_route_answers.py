"""What a text may answer a switched-on session's question with: choices only, or words too.

The mode is typed at the Mac (`/text on`, `/text on words`) and posted with `session_on`;
nothing a text says sets it. Over real HTTP on the loopback address, under Hermes's own
interpreter, through the stand-in imsg. The gateway client is stood in for: no gateway is
reached.
"""

from __future__ import annotations

import json
import unittest

from test_session_route import LABEL, PROFILE, QUESTION, SESSION_ID, SessionHarness, prompt_opened, session_on
from test_session_routing import ANSWER

CHOICES = ("main (Recommended)", "staging")
FIRST_QUESTION_ID = "question-at-the-gateway-1"
# What a phone in someone else's hands might text a choices-only session's question.
TEXTS_TO_A_CHOICES_ONLY_SESSION = (f"/s 1 {ANSWER}", "/s 1 yes", "/s 1 no", "/s 1 run make deploy", "/s 1 2 then deploy",
                                   "/s 1 two", "/s 1 /text on words", "/s 1 words", "/s 1 3", "/s 1 0", "/s 2 the README",
                                   "/s 2 1", "/s 1 2", "/s 2 yes")


def session_on_with(answers: object, session_id: str = SESSION_ID) -> dict:
    return {**session_on(session_id=session_id), "answers": answers}


class AnswerModeRouteTest(SessionHarness):
    async def test_a_session_on_with_no_mode_is_choices_only(self):
        await self.start_adapter()
        self.assertEqual((await self.event(session_on()))[:2], (202, None))
        self.assertIs(self.board.session_for(SESSION_ID).answers, self.session_board.AnswerMode.CHOICES)

    async def test_a_session_on_names_its_mode(self):
        await self.start_adapter()
        for answers, expected in (("words", "WORDS"), ("choices", "CHOICES")):
            with self.subTest(answers=answers):
                self.assertEqual((await self.event(session_on_with(answers, f"local-{answers}")))[0], 202)
                self.assertIs(self.board.session_for(f"local-{answers}").answers,
                              self.session_board.AnswerMode[expected])

    async def test_a_session_on_with_an_unknown_mode_is_a_400_and_changes_nothing(self):
        await self.start_adapter()
        await self.event(session_on_with("words"))
        for answers in ("free", "WORDS", "", None, 1, ["words"]):
            with self.subTest(answers=answers):
                self.assertEqual((await self.event(session_on_with(answers)))[0], 400)
                self.assertEqual((await self.event(session_on_with(answers, "local-new")))[0], 400)
        (session,) = self.board.sessions()
        self.assertEqual((session.session_id, session.answers), (SESSION_ID, self.session_board.AnswerMode.WORDS))

    async def test_a_second_session_on_changes_the_mode_and_keeps_the_number_and_the_open_prompts(self):
        await self.start_adapter()
        await self.event(session_on(session_id="local-first"))
        await self.event(session_on_with("words"))
        await self.prompt_opens(choices=CHOICES)
        before = self.board.session_for(SESSION_ID)
        self.assertEqual((await self.event(session_on()))[:2], (202, None))
        after = self.board.session_for(SESSION_ID)
        self.assertEqual((before.number, before.answers), (2, self.session_board.AnswerMode.WORDS))
        self.assertEqual((after.number, after.answers), (2, self.session_board.AnswerMode.CHOICES))
        self.assertEqual([prompt.number for prompt in self.board.prompts_of(SESSION_ID)], [1])
        self.assertEqual((after.profile, after.label), (PROFILE, LABEL))

    # --- the prompt's text names what the session takes -----------------------------------------

    async def test_a_choices_only_session_texts_numbered_choices_and_a_pick(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(choices=CHOICES)
        self.assertEqual(self.sent_texts(), [(f"Question 1 from {LABEL}:\n{QUESTION}\n1. main (Recommended)\n"
                                              "2. staging\n\nTo pick a choice: /s 1 1")])

    async def test_a_choices_only_session_texts_a_question_with_no_choices_as_waiting_at_the_mac(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual(self.sent_texts(), [(f"Question 1 from {LABEL}:\n{QUESTION}\n\nIt offers no choices to pick, "
                                              "so it waits at the Mac. Typed in the session, /text on words would let a "
                                              "text answer it in words.")])

    async def test_a_words_session_texts_a_pick_or_words(self):
        await self.start_adapter()
        await self.event(session_on_with("words"))
        await self.prompt_opens(choices=CHOICES)
        self.assertTrue(self.sent_texts()[0].endswith("\n\nTo pick a choice: /s 1 1, or to answer in words: "
                                                      "/s 1 your answer"))

    async def test_the_list_names_each_sessions_mode(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.event(session_on_with("words", "local-two"))
        await self.post(self.message(text="/s"))
        await self.settle(adapter)
        self.assertEqual(self.sent_texts(), [(f"Session 1, {LABEL} (choices only): nothing waiting\n"
                                              f"Session 2, {LABEL} (choices or words): nothing waiting")])

    # --- replies -------------------------------------------------------------------------------

    async def reply(self, adapter, text: str) -> None:
        self.assertEqual(await self.post(self.message(text=text)), 202)
        await self.settle(adapter)

    async def test_in_a_choices_only_session_words_are_refused_and_nothing_reaches_the_gateway(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(choices=CHOICES)
        self.record.unlink()
        calls = len(self.gateway.calls)
        await self.reply(adapter, f"/s 1 {ANSWER}")
        self.assertEqual(self.sent_texts(), [self.session_text.CHOICES_ONLY_TEXT])
        self.assertEqual((self.actions, len(self.gateway.calls)), ([], calls))
        adapter.handle_message.assert_not_awaited()

    async def test_in_a_choices_only_session_a_number_picks_with_the_recorded_ids(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(choices=CHOICES)
        request_id = self.gateway_asks(("Which file?", ("README.md", "NOTES.md")))
        await self.event(prompt_opened(request_id="request-batch"))
        self.record.unlink()
        await self.reply(adapter, "/s 1 2")
        await self.reply(adapter, "/s 2 1.")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.PickChoice(prompt_id=FIRST_QUESTION_ID, choice=2, choice_count=2),
            self.client_module.LockChoice(request_id=request_id, question_id="q0", choice=1, choice_count=2)])
        self.assertEqual(self.sent_texts(), [self.session_text.ANSWERED_TEXT] * 2)

    async def test_in_a_choices_only_session_no_string_a_text_carried_reaches_the_gateway(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(choices=CHOICES)
        await self.prompt_opens(text="Which file?", request_id="request-0002")
        for text in TEXTS_TO_A_CHOICES_ONLY_SESSION:
            await self.reply(adapter, text)
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.PickChoice(prompt_id=FIRST_QUESTION_ID, choice=2, choice_count=2)])
        adapter.handle_message.assert_not_awaited()

    async def test_a_words_session_still_sends_words_and_a_number_there_picks(self):
        adapter = await self.start_adapter()
        await self.event(session_on_with("words"))
        await self.prompt_opens(choices=CHOICES)
        await self.reply(adapter, f"/s 1 {ANSWER}")
        await self.reply(adapter, "/s 1 1")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.AnswerQuestion(prompt_id=FIRST_QUESTION_ID, words=ANSWER),
            self.client_module.PickChoice(prompt_id=FIRST_QUESTION_ID, choice=1, choice_count=2)])

    async def test_a_mode_typed_again_at_the_mac_takes_effect_on_the_open_prompt(self):
        adapter = await self.start_adapter()
        await self.event(session_on_with("words"))
        await self.prompt_opens(choices=CHOICES)
        await self.event(session_on())
        self.record.unlink()
        await self.reply(adapter, f"/s 1 {ANSWER}")
        self.assertEqual((self.actions, self.sent_texts()), ([], [self.session_text.CHOICES_ONLY_TEXT]))

    async def test_no_text_changes_a_sessions_mode(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(choices=CHOICES)
        for text in ("/s words", "/s on words", "/text on words", "/s 1 /text on words", "/s answers words",
                     '{"event": "session_on", "session_id": "' + SESSION_ID + '", "profile": "x", "answers": "words"}'):
            await self.reply(adapter, text)
        self.assertIs(self.board.session_for(SESSION_ID).answers, self.session_board.AnswerMode.CHOICES)

    async def test_the_route_logs_no_mode_value_it_refuses(self):
        await self.start_adapter()
        with self.assertLogs("imessage_shortcuts", level="WARNING") as logged:
            await self.event(raw=json.dumps(session_on_with("words-and-a-secret-value")).encode())
        self.assertNotIn("secret-value", "\n".join(logged.output))


class ApprovalAtTheMacRouteTest(SessionHarness):
    """An approval Hermes offers only as one run (as for a command its guard refused) is approved only at the Mac."""

    async def approval_opens(self, approval_choices: tuple[str, ...]):
        adapter = await self.start_adapter()
        await self.event(session_on())
        self.gateway_holds("approval", "make deploy", approval_choices=approval_choices)
        self.assertEqual((await self.event(prompt_opened(kind="approval", text="make deploy")))[0], 202)
        return adapter

    async def reply(self, adapter, text: str) -> None:
        self.assertEqual(await self.post(self.message(text=text)), 202)
        await self.settle(adapter)

    async def test_a_one_run_only_approval_is_texted_as_approvable_only_at_the_mac(self):
        await self.approval_opens(("once", "deny"))
        self.assertEqual(self.sent_texts(), [(f"Approval 1 from {LABEL}:\nmake deploy\n\nHermes allows this one only "
                                              "as a single run, as it does for a command its guard refused. To run "
                                              "it, approve it at the Mac.\nTo deny it: /s 1 no")])
        self.assertIs(self.board.prompt(1).approvable_by_text, False)

    async def test_yes_to_it_sends_nothing_not_even_an_attach_and_no_still_denies_it(self):
        adapter = await self.approval_opens(("once", "deny"))
        self.record.unlink()
        calls = len(self.gateway.calls)
        await self.reply(adapter, "/s 1 yes")
        self.assertEqual((self.actions, len(self.gateway.calls)), ([], calls))
        self.assertEqual(self.sent_texts(), [self.session_text.APPROVE_AT_THE_MAC_TEXT])
        await self.reply(adapter, "/s 1 no")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.AnswerApproval(prompt_id="approval-at-the-gateway-1", approve=False)])
        adapter.handle_message.assert_not_awaited()

    async def test_an_approval_with_no_choices_listed_is_approvable_only_at_the_mac(self):
        adapter = await self.approval_opens(())
        self.record.unlink()
        await self.reply(adapter, "/s 1 yes")
        self.assertEqual((self.actions, self.sent_texts()), ([], [self.session_text.APPROVE_AT_THE_MAC_TEXT]))

    async def test_an_approval_the_guard_was_unsure_about_is_approved_once_as_before(self):
        adapter = await self.approval_opens(("once", "deny", "session", "always"))
        self.assertTrue(self.sent_texts()[0].endswith("\n\nTo run it once: /s 1 yes\nTo deny it: /s 1 no"))
        await self.reply(adapter, "/s 1 yes")
        self.assertEqual([action for _, action in self.actions], [
            self.client_module.AnswerApproval(prompt_id="approval-at-the-gateway-1", approve=True)])

    async def test_the_list_marks_it(self):
        adapter = await self.approval_opens(("once", "deny"))
        self.record.unlink()
        await self.reply(adapter, "/s")
        self.assertEqual(self.sent_texts(), [f"Session 1, {LABEL} (choices only): approval 1 (at the Mac)"])


if __name__ == "__main__":
    unittest.main()
