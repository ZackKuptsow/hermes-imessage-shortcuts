"""The order of a session command's stages, per command: attach, act, confirm, then compose and send.

One recording stand-in logs, in one list, each request the gateway client sends (through the
real client, against the stand-in gateway), the session's report arriving, the reply being
composed, and the reply being sent. Over real HTTP on the loopback address, under Hermes's own
interpreter, through the stand-in imsg. No gateway is reached.
"""

from __future__ import annotations

import unittest
from unittest import mock

from support import plugin_module
from test_session_route import REQUEST_ID, SESSION_ID, SessionHarness, session_on
from test_session_routing import ANSWER

ATTACH = ("gateway", "session.resume")
COMPOSE = ("compose",)
SEND = ("send",)


class ReplyOrderTest(SessionHarness):
    def setUp(self):
        super().setUp()
        self.order: list[tuple[str, ...]] = []
        self.reports = plugin_module("session_reports")
        self.session_text_module = plugin_module("session_text")
        # The real client against the stand-in gateway, acting and looking, with one pause in a stop's wait.
        client = self.gateway.client(stop_wait_delays=(0,))
        for name, value in (("DEFAULT_CLIENT", client), ("act_on_session", client.act),
                            ("look_at_session", client.look)):
            patched = mock.patch.object(self.client_module, name, value)
            patched.start()
            self.addCleanup(patched.stop)
        self.report_on: dict[str, str] = {}  # gateway method -> the outcome the session reports after it
        recorded_rpc = self.gateway.rpc

        async def rpc(method, **params):
            self.order.append(("gateway", method))
            answer = await recorded_rpc(method, **params)
            if method in self.report_on:
                self.order.append(("report",))
                self.reports.REPORTS.record(SESSION_ID, REQUEST_ID, self.report_on[method])
            return answer
        self.gateway.rpc = rpc
        compose = self.session_text_module.compose_settled

        def recorded_compose(*arguments, **keywords):
            self.order.append(COMPOSE)
            return compose(*arguments, **keywords)
        composing = mock.patch.object(self.session_text_module, "compose_settled", recorded_compose)
        composing.start()
        self.addCleanup(composing.stop)

    async def run_command(self, text: str) -> list[tuple[str, ...]]:
        """Post *text* once the prompt's own text has gone; the order of everything after it."""
        adapter = self.adapter
        send = adapter._send_text

        async def recorded_send(*arguments, **keywords):
            self.order.append(SEND)
            return await send(*arguments, **keywords)
        self.order.clear()
        with mock.patch.object(adapter, "_send_text", recorded_send):
            self.assertEqual(await self.post(self.message(text=text)), 202)
            await self.settle(adapter)
        return list(self.order)

    async def opened(self, kind: str = "question", answers: str = "words", **opening) -> None:
        self.adapter = await self.start_adapter()
        await self.event({**session_on(), "answers": answers})
        await self.prompt_opens(kind=kind, **opening)

    async def test_an_answer_attaches_answers_looks_then_composes_and_sends(self):
        await self.opened()
        order = await self.run_command(f"/s 1 {ANSWER}")
        self.assertEqual(order, [ATTACH, ("gateway", "clarify.respond"), ATTACH, COMPOSE, SEND])

    async def approval_order(self, text: str, outcome: str) -> list[tuple[str, ...]]:
        await self.opened(kind="approval", text="make test")
        self.report_on = {"approval.respond": outcome}
        return await self.run_command(text)

    async def test_an_approval_attaches_approves_hears_the_report_then_composes_and_sends(self):
        order = await self.approval_order("/s 1 yes", "once")
        self.assertEqual(order, [ATTACH, ("gateway", "approval.respond"), ("report",), COMPOSE, SEND])
        self.assertEqual(self.sent_texts()[-1], "Done: approved once.")

    async def test_a_deny_attaches_denies_hears_the_report_then_composes_and_sends(self):
        order = await self.approval_order("/s 1 no", "deny")
        self.assertEqual(order, [ATTACH, ("gateway", "approval.respond"), ("report",), COMPOSE, SEND])
        self.assertEqual(self.sent_texts()[-1], "Done: denied.")

    async def test_a_pick_attaches_answers_hears_the_report_then_composes_and_sends(self):
        await self.opened(answers="choices", choices=("main", "staging"))
        self.report_on = {"clarify.respond": "submitted"}
        order = await self.run_command("/s 1 2")
        self.assertEqual(order, [ATTACH, ("gateway", "clarify.respond"), ("report",), COMPOSE, SEND])

    async def test_one_answer_of_a_batch_attaches_locks_looks_then_composes_and_sends(self):
        self.adapter = await self.start_adapter()
        await self.event({**session_on(), "answers": "words"})
        self.gateway_asks(("Which branch?", ()), ("Which file?", ()))
        self.gateway.answers["clarify.lock"] = {"status": "ok", "remaining": ["q0"]}
        await self.event({"event": "prompt_opened", "session_id": SESSION_ID, "request_id": REQUEST_ID,
                          "kind": "question", "text": "Which branch?"})
        request = self.gateway_requests[0]
        saved = {**request, "params": {**request["params"], "answers": {"q1": "README.md"}}}
        self.gateway.requests_in_turn = [[request], [saved]]
        order = await self.run_command("/s 2 README.md")
        self.assertEqual(order, [ATTACH, ("gateway", "clarify.lock"), ATTACH, COMPOSE, SEND])
        self.assertEqual(self.sent_texts()[-1], "Saved: your answer to question 2. The session still waits on question 1.")

    async def test_a_stop_attaches_interrupts_looks_for_the_end_then_composes_and_sends(self):
        self.adapter = await self.start_adapter()
        await self.event(session_on())
        self.gateway.resume_changes_in_turn = [{}, {"running": False}]
        order = await self.run_command("/s stop 1")
        self.assertEqual(order, [ATTACH, ("gateway", "session.interrupt"), ATTACH, COMPOSE, SEND])
        self.assertEqual(self.sent_texts()[-1], "Done: stopped.")

    async def test_a_stop_to_an_idle_session_sends_no_interrupt(self):
        self.adapter = await self.start_adapter()
        await self.event(session_on())
        self.gateway.answers["session.resume"]["running"] = False
        order = await self.run_command("/s stop 1")
        self.assertEqual(order, [ATTACH, COMPOSE, SEND])
        self.assertEqual(self.sent_texts()[-1], self.session_text.NOTHING_TO_STOP_TEXT)


if __name__ == "__main__":
    unittest.main()
