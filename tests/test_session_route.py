"""`POST /imessage/session`: the four events that change the board, and the prompt texts they send.

Over real HTTP on the loopback address, under Hermes's own interpreter, through the stand-in
imsg. The gateway client is stood in for: no gateway is reached.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import unittest
from unittest import mock

from support import SECRET, ZACK_EMAIL, ZACK_PHONE, plugin_module
from test_adapter import IMSG_NOT_STARTED, AdapterHarness
from test_session_gateway_client import FakeGateway, FakeRpcError

GATEWAY_COMMAND = "git push --force origin main"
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
        # Hermes took it, and a stop's turn was seen to end: the look afterwards (the stand-in
        # gateway, which `act` settles as Hermes would) then confirms it.
        self.action_result = self.client_module.ActionResult(self.client_module.Outcome.TAKEN, answer="resolved",
                                                             ended=True)
        act_patch = mock.patch.object(self.client_module, "act_on_session", self.act)
        act_patch.start()
        self.addCleanup(act_patch.stop)
        # No pause and no wait in a bounded wait, and a report store of this test's own.
        session_confirm = plugin_module("session_confirm")
        timing_patch = mock.patch.object(session_confirm, "TIMING", session_confirm.Timing(
            attempt_pauses=(0, 0), report_wait_seconds=0.0, report_poll_seconds=0.0))
        timing_patch.start()
        self.addCleanup(timing_patch.stop)
        session_reports = plugin_module("session_reports")
        reports_patch = mock.patch.object(session_reports, "REPORTS", session_reports.PromptReports())
        reports_patch.start()
        self.addCleanup(reports_patch.stop)
        retry_pause_patch = mock.patch.object(self.adapter_module, "REPLY_RETRY_PAUSE_SECONDS", 0)
        retry_pause_patch.start()
        self.addCleanup(retry_pause_patch.stop)
        # The gateway the listener reads a prompt's own words from: a stand-in, never a socket.
        self.gateway = FakeGateway(prompts=[])
        self.gateway_prompts = self.gateway.answers["session.resume"]["prompts"]
        self.gateway_requests = self.gateway.answers["session.resume"]["open_requests"]
        self.gateway_ids = itertools.count(1)
        client_patch = mock.patch.object(self.client_module, "DEFAULT_CLIENT", self.gateway.client())
        client_patch.start()
        self.addCleanup(client_patch.stop)
        # Anything here that would derive a real profile home, or start a gateway, fails loudly instead:
        # the listener now reads every prompt from the gateway, and the live one must never be reached.
        for target in ("hermes_cli.profiles.get_profile_dir", "hermes_cli.gateway_runtime.ensure_gateway_runtime"):
            refused = mock.patch(target, side_effect=AssertionError(f"{target} must not run in this suite"))
            refused.start()
            self.addCleanup(refused.stop)

    def gateway_holds(self, kind: str = "question", text: str = QUESTION, choices: tuple[str, ...] = (),
                      approval_choices: tuple[str, ...] = ("once", "deny", "session", "always")) -> str:
        """Open a prompt at the stand-in gateway, in the form Hermes's attach lists it; its id.

        An approval lists *approval_choices*, by default those of a command the guard was unsure
        about (`gateway/session_pending_controls.py`, `register`); once and deny alone is one it
        refused, or another Hermes offers only as one run.
        """
        prompt_id = f"{kind}-at-the-gateway-{next(self.gateway_ids)}"
        if kind == "approval":
            self.gateway_prompts.append({"kind": "approval", "prompt_id": prompt_id, "execution_generation": 2,
                                         "command": text, "description": "", "choices": list(approval_choices)})
        else:
            self.gateway_prompts.append({"kind": "clarify", "prompt_id": prompt_id, "execution_generation": 2,
                                         "question": text, "choices": list(choices), "multi_select": False})
        return prompt_id

    def gateway_asks(self, *questions: tuple[str, tuple[str, ...]], method: str = "clarify") -> str:
        """Open a batch request at the stand-in gateway, as the attach lists it under open_requests; its id.

        The shape seen live on 2026-12-08 (Hermes v0.23.1): one server request per batch, each
        question with its own qid.
        """
        request_id = f"srq-{next(self.gateway_ids):012d}"
        wire = [{"qid": f"q{index}", "question": text, "choices": list(choices), "multi_select": False}
                for index, (text, choices) in enumerate(questions)]
        self.gateway_requests.append({"id": request_id, "method": method,
                                      "params": {"questions": wire, "session_id": SESSION_ID}})
        return request_id

    async def prompt_opens(self, kind: str = "question", text: str = QUESTION, request_id: str = REQUEST_ID,
                           posted: str | None = None, choices: tuple[str, ...] = ()) -> tuple[int, str | None, bytes]:
        """A prompt opens at the gateway, then its event arrives, posting *posted* (the same words by default)."""
        self.gateway_holds(kind, text, choices)
        return await self.event(prompt_opened(kind=kind, text=text if posted is None else posted,
                                              request_id=request_id))

    def act(self, target, action):
        self.actions.append((target, action))
        if isinstance(self.action_result, Exception):
            raise self.action_result
        if self.action_result.outcome is self.client_module.Outcome.TAKEN:
            self.settle_at_the_gateway(action)
        return self.action_result

    def settle_at_the_gateway(self, action) -> None:
        """What Hermes does with an answer it took: the prompt, or a batch its last lock settled, leaves the attach."""
        if isinstance(action, (self.client_module.LockAnswer, self.client_module.LockChoice)):
            if not self.action_result.remaining:
                self.gateway_requests[:] = [request for request in self.gateway_requests
                                            if request["id"] != action.request_id]
        elif hasattr(action, "prompt_id"):
            self.gateway_prompts[:] = [prompt for prompt in self.gateway_prompts
                                       if prompt["prompt_id"] != action.prompt_id]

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
        await self.prompt_opens()
        self.assertEqual((await self.event(session_off()))[:2], (202, None))
        self.assertEqual((self.board.sessions(), self.board.prompt(1)), ((), None))

    async def test_an_event_about_a_session_not_switched_on_is_dropped_saying_so(self):
        await self.start_adapter()
        for payload in (session_off(), prompt_opened(), prompt_closed()):
            with self.subTest(event=payload["event"]):
                self.assertEqual((await self.event(payload))[:2], (204, "session"))
        self.assertEqual(self.imsg_calls(), [])

    # --- prompts --------------------------------------------------------------------------

    async def test_an_approval_texts_the_gateways_own_command_and_never_the_posted_one(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_prompts.append({"kind": "approval", "prompt_id": "approval-7", "execution_generation": 2,
                                     "command": GATEWAY_COMMAND, "description": "", "choices": ["once", "deny"]})
        self.assertEqual((await self.event(prompt_opened(kind="approval", text="make test")))[0], 202)
        (sent,) = self.sent_texts()
        self.assertIn(GATEWAY_COMMAND, sent)
        self.assertNotIn("make test", sent)
        self.assertEqual(self.board.prompt(1).prompt_id, "approval-7")

    async def test_a_question_texts_the_gateways_own_question_and_choices_and_never_the_posted_one(self):
        await self.start_adapter()
        await self.event(session_on())
        status = (await self.prompt_opens(text="Ship to main or staging?", posted=QUESTION,
                                          choices=("main", "staging **now**")))[0]
        self.assertEqual(status, 202)
        self.assertEqual(self.sent_texts(), [(f"Question 1 from {LABEL}:\nShip to main or staging?\n1. main\n"
                                              "2. staging now\n\nTo pick a choice: /s 1 1")])
        self.assertEqual(self.board.prompt(1).text, "Ship to main or staging?")

    async def test_a_question_the_attach_lists_only_under_open_requests_is_texted_with_a_number(self):
        # The live shape of 2026-12-08: prompts empty, the question in one clarify request.
        await self.start_adapter()
        await self.event(session_on())
        request_id = self.gateway_asks(("Ship to main or staging?", ("main", "staging")))
        self.assertEqual((await self.event(prompt_opened(text=QUESTION)))[:2], (202, None))
        self.assertEqual(self.sent_texts(), [(f"Question 1 from {LABEL}:\nShip to main or staging?\n1. main\n"
                                              "2. staging\n\nTo pick a choice: /s 1 1")])
        prompt = self.board.prompt(1)
        self.assertEqual((prompt.prompt_id, prompt.question_id, prompt.request_id), (request_id, "q0", REQUEST_ID))

    async def test_a_batch_of_three_is_one_text_with_a_number_for_each_question(self):
        await self.start_adapter()
        await self.event(session_on())
        request_id = self.gateway_asks(("Which branch?", ("main", "staging")), ("Which file?", ()),
                                       ("Run the tests first?", ("yes", "no")))
        self.assertEqual((await self.event(prompt_opened(text=QUESTION)))[:2], (202, None))
        self.assertEqual(self.sent_texts(), [(
            f"3 questions from {LABEL}:\n\nQuestion 1:\nWhich branch?\n1. main\n2. staging\nTo pick a choice: /s 1 1\n\n"
            "Question 2:\nWhich file?\nIt offers no choices to pick, so it waits at the Mac. Typed in the session, "
            "/text on words would let a text answer it in words.\n\n"
            "Question 3:\nRun the tests first?\n1. yes\n2. no\nTo pick a choice: /s 3 1\n\n"
            "Each question needs its own reply.")])
        self.assertEqual([(prompt.number, prompt.prompt_id, prompt.question_id, prompt.request_id)
                          for prompt in self.board.prompts_of(SESSION_ID)],
                         [(1, request_id, "q0", REQUEST_ID), (2, request_id, "q1", REQUEST_ID),
                          (3, request_id, "q2", REQUEST_ID)])
        self.assertEqual(self.gateway.methods(), ["session.resume"])

    async def test_one_close_takes_every_question_of_a_batch_and_no_number_is_reused(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_asks(("Which branch?", ()), ("Which file?", ()))
        await self.event(prompt_opened())
        self.assertEqual((await self.event(prompt_closed()))[:2], (202, None))
        self.assertEqual(self.board.prompts_of(SESSION_ID), ())
        self.gateway_requests.clear()
        await self.prompt_opens(request_id="request-later")
        self.assertTrue(self.sent_texts()[-1].startswith(f"Question 3 from {LABEL}:"))

    async def test_a_batch_whose_text_could_not_be_sent_leaves_the_board_whole(self):
        await self.start_adapter()
        await self.event(session_on())
        self.fake_imsg_answers(IMSG_NOT_STARTED, exit_code=1)
        self.gateway_asks(("Which branch?", ()), ("Which file?", ()))
        self.assertEqual((await self.event(prompt_opened()))[0], 502)
        self.assertEqual(self.board.prompts_of(SESSION_ID), ())

    async def test_a_batch_that_would_pass_the_cap_is_refused_whole_and_nothing_of_it_is_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        for index in range(self.session_board.MAXIMUM_OPEN_PROMPTS - 2):
            await self.prompt_opens(request_id=f"request-{index}")
        self.record.unlink()
        self.gateway_asks(("Which branch?", ()), ("Which file?", ()), ("Run the tests first?", ()))
        self.assertEqual((await self.event(prompt_opened(request_id="request-batch")))[:2], (409, None))
        self.assertEqual((self.imsg_calls(), len(self.board.prompts_of(SESSION_ID))),
                         ([], self.session_board.MAXIMUM_OPEN_PROMPTS - 2))

    async def test_a_sudo_or_secret_request_is_never_read_or_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        for method in ("sudo", "secret"):
            self.gateway_asks((f"{method} prompt words", ()), method=method)
        self.assertEqual((await self.event(prompt_opened()))[:2], (424, None))
        self.gateway_prompts.append({"kind": "clarify", "prompt_id": "clarify-beside", "execution_generation": 2,
                                     "question": QUESTION, "choices": [], "multi_select": False})
        self.assertEqual((await self.event(prompt_opened(request_id="request-beside")))[0], 202)
        (sent,) = self.sent_texts()
        self.assertNotIn("prompt words", sent)
        self.assertEqual([prompt.prompt_id for prompt in self.board.prompts_of(SESSION_ID)], ["clarify-beside"])

    async def test_a_batch_question_texts_the_gateways_words_and_never_the_posted_ones(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_asks(("Ship to main or staging?", ()))
        self.assertEqual((await self.event(prompt_opened(text="Delete the repository?")))[0], 202)
        (sent,) = self.sent_texts()
        self.assertIn("Ship to main or staging?", sent)
        self.assertNotIn("Delete the repository?", sent)

    async def test_a_batch_beside_a_new_prompt_or_another_batch_texts_nothing(self):
        await self.start_adapter()
        await self.event(session_on())
        cases = {"a prompt and a batch": lambda: (self.gateway_holds(), self.gateway_asks(("Which file?", ()))),
                 "two batches": lambda: (self.gateway_asks(("Which file?", ())), self.gateway_asks(("Which?", ())))}
        for label, opens in cases.items():
            with self.subTest(label):
                self.gateway_prompts.clear()
                self.gateway_requests.clear()
                opens()
                self.assertEqual((await self.event(prompt_opened()))[:2], (424, None))
        self.assertEqual((self.imsg_calls(), self.board.prompts_of(SESSION_ID)), ([], ()))

    async def test_the_gateway_is_read_in_the_sessions_own_profile_for_the_events_kind(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_holds("approval", COMMAND)
        await self.prompt_opens(kind="question")
        self.assertEqual(self.gateway.found_for, [PROFILE])
        self.assertTrue(self.sent_texts()[0].startswith(f"Question 1 from {LABEL}:\n{QUESTION}\n"))

    async def test_a_prompt_the_board_numbered_already_is_never_texted_again(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(request_id="request-a")
        self.assertEqual((await self.event(prompt_opened(request_id="request-b")))[0], 424)
        await self.prompt_opens(text="Which file?", request_id="request-c")
        self.assertEqual([prompt.prompt_id for prompt in self.board.prompts_of(SESSION_ID)],
                         ["question-at-the-gateway-1", "question-at-the-gateway-2"])
        self.assertEqual(len(self.sent_texts()), 2)
        self.assertTrue(self.sent_texts()[1].startswith(f"Question 2 from {LABEL}:\nWhich file?\n"))

    # --- a prompt whose own copy cannot be read is not texted ---------------------------

    async def test_an_attach_that_fails_texts_nothing_and_leaves_the_board_unchanged(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_holds()
        failures = {"no gateway found": ("find_raises", OSError("no socket")),
                    "the attach refused": ("raise_on", FakeRpcError("permission_denied")),
                    "the connection lost": ("connect_raises", OSError("closed"))}
        for label, (where, error) in failures.items():
            with self.subTest(label):
                if where == "raise_on":
                    self.gateway.raise_on["session.resume"] = error
                else:
                    setattr(self.gateway, where, error)
                status, dropped, body = await self.event(prompt_opened())
                self.assertEqual((status, dropped, body), (424, None, b""))
                self.gateway.find_raises = self.gateway.connect_raises = None
                self.gateway.raise_on.clear()
        self.assertEqual((self.imsg_calls(), self.board.prompts_of(SESSION_ID)), ([], ()))

    async def test_an_attach_with_no_one_new_prompt_of_the_kind_texts_nothing(self):
        await self.start_adapter()
        await self.event(session_on())
        cases = {"no prompt": [], "only the other kind": [("approval", COMMAND)],
                 "two of the kind": [("question", QUESTION), ("question", "Which file?")]}
        for label, held in cases.items():
            with self.subTest(label):
                self.gateway_prompts.clear()
                for kind, text in held:
                    self.gateway_holds(kind, text)
                self.assertEqual((await self.event(prompt_opened()))[:2], (424, None))
        self.assertEqual((self.imsg_calls(), self.board.prompts_of(SESSION_ID)), ([], ()))
        self.assertEqual(set(self.gateway.methods()), {"session.resume"})

    async def test_a_prompt_whose_gateway_copy_has_no_words_is_not_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway_holds("approval", " ")
        self.assertEqual((await self.event(prompt_opened(kind="approval", text=COMMAND)))[0], 424)
        self.assertEqual((self.imsg_calls(), self.board.prompt(1)), ([], None))

    async def test_a_session_switched_off_while_the_gateway_is_read_gets_nothing_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        self.gateway.on_resume = lambda: self.board.switch_off(SESSION_ID)
        self.assertEqual((await self.prompt_opens())[:2], (204, "session"))
        self.assertEqual(self.imsg_calls(), [])

    async def test_a_question_is_texted_to_the_first_handle_with_its_number_and_reply(self):
        await self.start_adapter()
        await self.event({**session_on(), "answers": "words"})
        self.assertEqual((await self.prompt_opens())[:2], (202, None))
        self.assertEqual(self.argument(0, TO_ARGUMENT_PREFIX), ZACK_PHONE)
        self.assertEqual(self.sent_texts(), [f"Question 1 from {LABEL}:\n{QUESTION}\n\nTo answer: /s 1 your answer"])
        self.assertEqual((self.board.prompt(1).request_id, self.board.prompt(1).prompt_id),
                         (REQUEST_ID, "question-at-the-gateway-1"))

    async def test_the_first_handle_decides_even_when_it_is_an_email_address(self):
        (self.home / "data/imessage/zack-handles.txt").write_text(f"{ZACK_EMAIL}\n{ZACK_PHONE}\n")
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual(self.argument(0, TO_ARGUMENT_PREFIX), ZACK_EMAIL)

    async def test_an_approvals_command_is_texted_exactly_as_the_gateway_holds_it(self):
        await self.start_adapter()
        await self.event(session_on())
        self.assertEqual((await self.prompt_opens(kind="approval", text=COMMAND))[0], 202)
        self.assertEqual(self.sent_texts(), [
            f"Approval 1 from {LABEL}:\n{COMMAND}\n\nTo run it once: /s 1 yes\nTo deny it: /s 1 no"])

    async def test_markdown_in_a_question_goes_out_as_plain_text(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens(text="Use **main** or `staging`?")
        self.assertIn("\nUse main or staging?\n", self.sent_texts()[0])

    async def test_the_same_prompt_posted_twice_is_texted_once_and_read_once(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual((await self.event(prompt_opened()))[:2], (204, "duplicate"))
        self.assertEqual((len(self.imsg_calls()), self.gateway.methods()), (1, ["session.resume"]))

    async def test_a_prompt_past_the_cap_is_refused_with_409_and_not_texted(self):
        await self.start_adapter()
        await self.event(session_on())
        for index in range(self.session_board.MAXIMUM_OPEN_PROMPTS):
            await self.prompt_opens(request_id=f"request-{index}")
        self.record.unlink()
        attaches = len(self.gateway.calls)
        self.assertEqual((await self.prompt_opens(request_id="request-one-more"))[0], 409)
        self.assertEqual((self.imsg_calls(), len(self.gateway.calls)), ([], attaches))

    async def test_a_prompt_whose_text_could_not_be_sent_is_a_502_and_leaves_the_board(self):
        await self.start_adapter()
        await self.event(session_on())
        self.fake_imsg_answers(IMSG_NOT_STARTED, exit_code=1)
        status, dropped, body = await self.prompt_opens()
        self.assertEqual((status, dropped, json.loads(body)), (502, None, {"disposition": "not_started"}))
        self.assertIsNone(self.board.prompt(1))
        self.assertNotIn(QUESTION.encode(), body)

    async def test_a_closed_prompt_leaves_the_board_and_its_number_is_never_reused(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual((await self.event(prompt_closed()))[:2], (202, None))
        self.assertIsNone(self.board.prompt(1))
        self.gateway_prompts.clear()
        await self.prompt_opens()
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
        await self.prompt_opens()
        adapter.handle_message.assert_not_awaited()

    # --- what the route leaves in the log --------------------------------------------------

    async def test_the_route_logs_an_events_kind_and_nothing_of_it(self):
        await self.start_adapter()
        with self.assertLogs("imessage_shortcuts", level="DEBUG") as logged:
            statuses = [(await self.event(session_on()))[0],
                        (await self.prompt_opens(kind="approval", text=COMMAND))[0],
                        (await self.event(prompt_opened(request_id="request-x", text=f"{QUESTION}\x00")))[0],
                        (await self.event(prompt_closed()))[0],
                        (await self.event(prompt_closed(session_id="local-unknown")))[0],
                        (await self.event(session_on(), secret=SECRET))[0],
                        (await self.event(prompt_opened(request_id="request-y")))[0]]
            self.gateway.raise_on["session.resume"] = FakeRpcError(f"refused {QUESTION} for {SESSION_ID}")
            statuses.append((await self.event(prompt_opened(request_id="request-z")))[0])
            del self.gateway.raise_on["session.resume"]
            self.gateway_prompts.clear()
            self.fake_imsg_answers(IMSG_NOT_STARTED, exit_code=1)
            statuses.append((await self.prompt_opens())[0])
            statuses.append((await self.event(session_off()))[0])
        self.assertEqual(statuses, [202, 202, 400, 202, 204, 401, 424, 424, 502, 202])  # every path that logs
        messages = [record.getMessage() for record in logged.records]
        self.assertIn("[imessage_shortcuts] took a session event: prompt_opened", messages)
        self.assertIn("[imessage_shortcuts] refused a session event: no prompt to text (no_open_prompt)", messages)
        self.assertIn("[imessage_shortcuts] refused a session event: no prompt to text (FakeRpcError)", messages)
        for message in messages:
            for kept_out in (QUESTION, "rm -rf", LABEL, SESSION_ID, REQUEST_ID, PROFILE, "local-unknown", "-at-the-gateway-",
                             "5550100199", "010-0199", ZACK_EMAIL, QUESTION_SECRET, SECRET):
                with self.subTest(message=message, kept_out=kept_out):
                    self.assertNotIn(kept_out, message)

    async def test_a_closed_prompts_outcome_word_is_logged_beside_the_events_kind(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        with self.assertLogs("imessage_shortcuts", level="INFO") as logged:
            status = (await self.event({**prompt_closed(), "outcome": "timed_out"}))[0]
        self.assertEqual(status, 202)
        self.assertIn("[imessage_shortcuts] took a session event: prompt_closed (timed_out)",
                      [record.getMessage() for record in logged.records])

    async def test_a_closed_prompt_with_no_outcome_is_logged_by_its_kind_alone(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        with self.assertLogs("imessage_shortcuts", level="INFO") as logged:
            await self.event(prompt_closed())
        self.assertIn("[imessage_shortcuts] took a session event: prompt_closed",
                      [record.getMessage() for record in logged.records])


if __name__ == "__main__":
    unittest.main()
