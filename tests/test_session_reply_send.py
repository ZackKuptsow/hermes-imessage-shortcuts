"""A session command's reply is sent once, and sent again only when imsg says nothing went out.

Over real HTTP on the loopback address, under Hermes's own interpreter, through the stand-in
imsg. The gateway client is stood in for: no gateway is reached.
"""

from __future__ import annotations

import unittest

from test_adapter import IMSG_MAY_HAVE_COMPLETED, IMSG_NOT_STARTED, IMSG_SENT
from test_session_route import SessionHarness, session_on
from test_session_routing import ANSWER


class SessionReplySendTest(SessionHarness):
    async def answered(self, *imsg_answers: tuple[str, int]):
        """Switch a session on with a question, then answer it with imsg answering each send in turn."""
        adapter = await self.start_adapter()
        await self.event({**session_on(), "answers": "words"})
        await self.prompt_opens()
        self.record.unlink()  # the prompt's own text
        self.fake_imsg_answers_in_turn(*imsg_answers)
        with self.assertLogs("imessage_shortcuts", level="DEBUG") as logged:
            self.assertEqual(await self.post(self.message(text=f"/s 1 {ANSWER}")), 202)
            await self.settle(adapter)
        return [record.getMessage() for record in logged.records]

    async def test_a_reply_imsg_never_started_is_sent_again_until_it_goes(self):
        await self.answered((IMSG_NOT_STARTED, 1), (IMSG_NOT_STARTED, 1), (IMSG_SENT, 0))
        self.assertEqual(self.sent_texts(), [self.session_text.ANSWERED_TEXT] * 3)

    async def test_the_sends_are_bounded_at_three_and_the_failure_is_logged_by_its_outcome_word(self):
        messages = await self.answered((IMSG_NOT_STARTED, 1))
        self.assertEqual(len(self.sent_texts()), 3)
        self.assertIn("[imessage_shortcuts] a session reply was not sent (answered) after 3 attempt(s)", messages)
        for message in messages:
            self.assertNotIn(ANSWER, message)

    async def test_a_reply_that_may_have_gone_out_is_never_sent_again(self):
        messages = await self.answered((IMSG_MAY_HAVE_COMPLETED, 1))
        self.assertEqual(len(self.sent_texts()), 1)
        self.assertIn("[imessage_shortcuts] a session reply was not sent (answered) after 1 attempt(s)", messages)

    async def test_a_reply_sent_at_once_is_sent_once(self):
        await self.answered((IMSG_SENT, 0))
        self.assertEqual(self.sent_texts(), [self.session_text.ANSWERED_TEXT])

    def test_the_bound_is_three_sends(self):
        self.assertEqual(self.adapter_module.REPLY_SEND_ATTEMPTS, 3)


if __name__ == "__main__":
    unittest.main()
