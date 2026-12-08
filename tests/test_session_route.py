"""`POST /imessage/session`: the four events that change the board, and the prompt texts they send.

Over real HTTP on the loopback address, under Hermes's own interpreter, through the stand-in
imsg. The gateway client is stood in for: no gateway is reached.
"""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest import mock

from support import SECRET, ZACK_EMAIL, ZACK_PHONE, plugin_module
from test_adapter import IMSG_NOT_STARTED, AdapterHarness

LABEL = "dotfiles-label"
PROFILE = "coder"
QUESTION = "Which branch should the fix land on?"
COMMAND = "rm -rf build/*.o && echo `date` **done**"
QUESTION_SECRET = "q" * 40
REQUEST_ID = "request-0001"
SESSION_ID = "local-0123456789abcdef"
SESSION_ROUTE = "/imessage/session"
TEXT_ARGUMENT_PREFIX = "--text="
TO_ARGUMENT_PREFIX = "--to="


def session_on(session_id: str = SESSION_ID, label: str = LABEL, profile: str = PROFILE) -> dict:
    return {"event": "session_on", "session_id": session_id, "profile": profile, "label": label}


def session_off(session_id: str = SESSION_ID) -> dict:
    return {"event": "session_off", "session_id": session_id}


def prompt_opened(kind: str = "question", text: str = QUESTION, request_id: str = REQUEST_ID,
                  session_id: str = SESSION_ID) -> dict:
    return {"event": "prompt_opened", "session_id": session_id, "request_id": request_id, "kind": kind, "text": text}


def prompt_closed(request_id: str = REQUEST_ID, session_id: str = SESSION_ID) -> dict:
    return {"event": "prompt_closed", "session_id": session_id, "request_id": request_id}


class SessionHarness(AdapterHarness):
    """The listener with session control on, a board of its own, and the gateway client stood in for."""

    def setUp(self):
        super().setUp()
        self.session_environment = mock.patch.dict(os.environ, {
            "IMESSAGE_SHORTCUTS_QUESTION_SECRET": QUESTION_SECRET, "IMESSAGE_SHORTCUTS_SESSION_CONTROL": "on"})
        self.session_environment.start()
        self.addCleanup(self.session_environment.stop)
        self.session_board = plugin_module("session_board")
        self.board = self.session_board.SessionBoard()
        board_patch = mock.patch.object(self.session_board, "BOARD", self.board)
        board_patch.start()
        self.addCleanup(board_patch.stop)
        self.client_module = plugin_module("gateway_session_client")
        self.session_text = plugin_module("session_text")
        self.actions: list[tuple[object, object]] = []
        self.action_result = self.client_module.ActionResult(self.client_module.Outcome.DONE)
        act_patch = mock.patch.object(self.client_module, "act_on_session", self.act)
        act_patch.start()
        self.addCleanup(act_patch.stop)

    def act(self, target, action):
        self.actions.append((target, action))
        if isinstance(self.action_result, Exception):
            raise self.action_result
        return self.action_result

    async def event(self, payload: object = None, secret: str | None = QUESTION_SECRET,
                    raw: bytes | None = None) -> tuple[int, str | None, bytes]:
        """POST one event to the session route: the status, the drop-reason header, the body."""
        return await self.request(SESSION_ROUTE, payload, secret, raw)

    def argument(self, call_index: int, prefix: str) -> str:
        """The value of one `--name=value` argument the stand-in imsg was given."""
        return next(value[len(prefix):] for value in self.imsg_calls()[call_index] if value.startswith(prefix))

    def sent_texts(self) -> list[str]:
        return [self.argument(index, TEXT_ARGUMENT_PREFIX) for index in range(len(self.imsg_calls()))]

    async def settle(self, adapter) -> None:
        """Wait for what the listener handed to the background; anything it raised fails the test."""
        await asyncio.gather(*list(adapter._background_tasks))


class SessionRouteTest(SessionHarness):
    # --- who may post, and when the route exists -----------------------------------------

    async def test_with_session_control_off_the_route_does_not_exist(self):
        for value in ("", "0", "off", "false", "no", "maybe"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": value}):
                adapter = await self.start_adapter()
                for secret in (QUESTION_SECRET, SECRET, None):
                    self.assertEqual((await self.event(session_on(), secret=secret))[0], 404)
                await adapter.disconnect()
        self.assertEqual(self.board.sessions(), ())

    async def test_without_a_question_secret_session_control_refuses_to_start(self):
        with mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_QUESTION_SECRET": ""}), \
                self.assertRaises(self.adapter_module.StartupRefusedError) as refused:
            self.adapter_module.read_startup_settings()
        self.assertIn("IMESSAGE_SHORTCUTS_SESSION_CONTROL", str(refused.exception))

    async def test_only_the_question_secret_opens_the_route(self):
        await self.start_adapter()
        for secret in (SECRET, QUESTION_SECRET[:-1] + "x", "", None):
            with self.subTest(secret=secret):
                self.assertEqual((await self.event(session_on(), secret=secret))[0], 401)
        self.assertEqual(self.board.sessions(), ())

    async def test_while_the_platform_is_not_serving_the_route_answers_503(self):
        adapter = await self.start_adapter()
        adapter._settings = None
        self.assertEqual((await self.event(session_on()))[0], 503)
        self.assertEqual(self.board.sessions(), ())

    async def test_a_peer_off_the_loopback_address_is_refused(self):
        from aiohttp.test_utils import make_mocked_request

        adapter = await self.start_adapter()
        transport = mock.Mock()
        transport.get_extra_info.return_value = ("192.168.1.20", 50_000)
        request = make_mocked_request("POST", SESSION_ROUTE, headers={"X-Hermes-Secret": QUESTION_SECRET},
                                      transport=transport)
        self.assertEqual((await adapter._handle_session_event(request)).status, 403)

    # --- sessions -------------------------------------------------------------------------

    async def test_a_session_switched_on_is_on_the_board(self):
        await self.start_adapter()
        self.assertEqual((await self.event(session_on()))[:2], (202, None))
        (session,) = self.board.sessions()
        self.assertEqual((session.session_id, session.profile, session.label), (SESSION_ID, PROFILE, LABEL))
        self.assertEqual(self.imsg_calls(), [])

    async def test_a_session_past_the_cap_is_refused_with_409(self):
        await self.start_adapter()
        for index in range(self.session_board.MAXIMUM_SESSIONS):
            self.assertEqual((await self.event(session_on(session_id=f"local-{index}")))[0], 202)
        self.assertEqual((await self.event(session_on(session_id="local-one-more")))[0], 409)
        self.assertIsNone(self.board.session_for("local-one-more"))

    async def test_a_session_switched_off_leaves_the_board_with_its_prompts(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened())
        self.assertEqual((await self.event(session_off()))[:2], (202, None))
        self.assertEqual((self.board.sessions(), self.board.prompt(1)), ((), None))

    async def test_an_event_about_a_session_not_switched_on_is_dropped_saying_so(self):
        await self.start_adapter()
        for payload in (session_off(), prompt_opened(), prompt_closed()):
            with self.subTest(event=payload["event"]):
                self.assertEqual((await self.event(payload))[:2], (204, "session"))
        self.assertEqual(self.imsg_calls(), [])

    # --- prompts --------------------------------------------------------------------------

    async def test_a_question_is_texted_to_the_first_handle_with_its_number_and_reply(self):
        await self.start_adapter()
        await self.event(session_on())
        self.assertEqual((await self.event(prompt_opened()))[:2], (202, None))
        self.assertEqual(self.argument(0, TO_ARGUMENT_PREFIX), ZACK_PHONE)
        self.assertEqual(self.sent_texts(), [f"Question 1 from {LABEL}:\n{QUESTION}\n\nTo answer: /s 1 your answer"])
        self.assertEqual(self.board.prompt(1).request_id, REQUEST_ID)

    async def test_the_first_handle_decides_even_when_it_is_an_email_address(self):
        (self.home / "data/imessage/zack-handles.txt").write_text(f"{ZACK_EMAIL}\n{ZACK_PHONE}\n")
        await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened())
        self.assertEqual(self.argument(0, TO_ARGUMENT_PREFIX), ZACK_EMAIL)

    async def test_an_approvals_command_is_texted_exactly_as_posted(self):
        await self.start_adapter()
        await self.event(session_on())
        self.assertEqual((await self.event(prompt_opened(kind="approval", text=COMMAND)))[0], 202)
        self.assertEqual(self.sent_texts(), [
            f"Approval 1 from {LABEL}:\n{COMMAND}\n\nTo run it once: /s 1 yes\nTo deny it: /s 1 no"])

    async def test_markdown_in_a_question_goes_out_as_plain_text(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened(text="Use **main** or `staging`?"))
        self.assertIn("\nUse main or staging?\n", self.sent_texts()[0])

    async def test_the_same_prompt_posted_twice_is_texted_once(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened())
        self.assertEqual((await self.event(prompt_opened()))[:2], (204, "duplicate"))
        self.assertEqual(len(self.imsg_calls()), 1)

    async def test_a_prompt_past_the_cap_is_refused_with_409_and_not_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        for index in range(self.session_board.MAXIMUM_OPEN_PROMPTS):
            await self.event(prompt_opened(request_id=f"request-{index}"))
        self.record.unlink()
        self.assertEqual((await self.event(prompt_opened(request_id="request-one-more")))[0], 409)
        self.assertEqual(self.imsg_calls(), [])

    async def test_a_prompt_whose_text_could_not_be_sent_is_a_502_and_leaves_the_board(self):
        await self.start_adapter()
        await self.event(session_on())
        self.fake_imsg_answers(IMSG_NOT_STARTED, exit_code=1)
        status, dropped, body = await self.event(prompt_opened())
        self.assertEqual((status, dropped, json.loads(body)), (502, None, {"disposition": "not_started"}))
        self.assertIsNone(self.board.prompt(1))
        self.assertNotIn(QUESTION.encode(), body)

    async def test_a_closed_prompt_leaves_the_board_and_its_number_is_never_reused(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened())
        self.assertEqual((await self.event(prompt_closed()))[:2], (202, None))
        self.assertIsNone(self.board.prompt(1))
        await self.event(prompt_opened())
        self.assertTrue(self.sent_texts()[-1].startswith(f"Question 2 from {LABEL}:"))

    async def test_a_malformed_event_is_refused_and_changes_nothing(self):
        await self.start_adapter()
        await self.event(session_on())
        for raw in (b"{not json", json.dumps({"event": "session_create"}).encode(),
                    json.dumps(prompt_opened(kind="sudo")).encode(), json.dumps(prompt_opened(text=" ")).encode(),
                    json.dumps(prompt_opened(text=f"{QUESTION}\x00")).encode(),
                    json.dumps(session_on(session_id="")).encode()):
            with self.subTest(raw=raw[:40]):
                self.assertEqual((await self.event(raw=raw))[0], 400)
        self.assertEqual((len(self.board.sessions()), self.board.prompt(1)), (1, None))
        self.assertEqual(self.imsg_calls(), [])

    async def test_an_event_reaches_no_session_so_the_model_never_sees_it(self):
        adapter = await self.start_adapter()
        await self.event(session_on())
        await self.event(prompt_opened())
        adapter.handle_message.assert_not_awaited()

    # --- what the route leaves in the log --------------------------------------------------

    async def test_the_route_logs_an_events_kind_and_nothing_of_it(self):
        await self.start_adapter()
        with self.assertLogs("imessage_shortcuts", level="DEBUG") as logged:
            statuses = [(await self.event(session_on()))[0],
                        (await self.event(prompt_opened(kind="approval", text=COMMAND)))[0],
                        (await self.event(prompt_opened(request_id="request-x", text=f"{QUESTION}\x00")))[0],
                        (await self.event(prompt_closed()))[0],
                        (await self.event(prompt_closed(session_id="local-unknown")))[0],
                        (await self.event(session_on(), secret=SECRET))[0]]
            self.fake_imsg_answers(IMSG_NOT_STARTED, exit_code=1)
            statuses.append((await self.event(prompt_opened()))[0])
            statuses.append((await self.event(session_off()))[0])
        self.assertEqual(statuses, [202, 202, 400, 202, 204, 401, 502, 202])  # every path that logs was taken
        messages = [record.getMessage() for record in logged.records]
        self.assertIn("[imessage_shortcuts] took a session event: prompt_opened", messages)
        for message in messages:
            for kept_out in (QUESTION, "rm -rf", LABEL, SESSION_ID, REQUEST_ID, PROFILE, "local-unknown",
                             "5550100199", "010-0199", ZACK_EMAIL, QUESTION_SECRET, SECRET):
                with self.subTest(message=message, kept_out=kept_out):
                    self.assertNotIn(kept_out, message)


if __name__ == "__main__":
    unittest.main()
