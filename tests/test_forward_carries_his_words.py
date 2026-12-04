"""household_forward posts the text Zack sent, whatever the model passes as `command` (Issue #32).

Each turn is run as the gateway runs it: the listener takes the text and hands the gateway an
event, and the tool is called in a context bound with that event's message id, as the
gateway's `set_session_vars` binds it for the turn.
"""

from __future__ import annotations

import asyncio
import contextvars
import io
import json
from http import HTTPStatus
from unittest import mock

from support import plugin_module
from test_adapter import AdapterHarness

FUNCTION_URL = "https://function.example.invalid/"
HOUSEHOLD_SECRET = "h" * 64
MODELS_COPY = "todo runbook two"  # the model's copy of SENT, as seen 2026-11-06
NOT_FORWARDED = "Not forwarded"
SENT = "my todo runbook two"
SENT_NEXT = "my todo runbook three"


class FunctionResponse(io.BytesIO):
    """What urlopen returns: a body that is a context manager, with the status beside it."""

    def __init__(self, status: int, body: bytes = b""):
        super().__init__(body)
        self.status = status


class ForwardCarriesHisWordsTest(AdapterHarness):
    def setUp(self):
        super().setUp()
        (self.home / "data/imessage/household-function-url").write_text(f"{FUNCTION_URL}\n")
        self.function_requests = []
        self.held_texts = plugin_module("held_texts")
        self.held_texts.LATEST_TEXTS.clear()
        self.addCleanup(self.held_texts.LATEST_TEXTS.clear)
        self.tools = plugin_module("tools")
        household = plugin_module("household")
        real_forward = household.forward_household_command

        def forward(*arguments, **keywords):
            return real_forward(*arguments, opener=self.open_function, secret_reader=lambda: HOUSEHOLD_SECRET,
                                **keywords)

        patcher = mock.patch.object(household, "forward_household_command", forward)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_function(self, request, timeout):
        self.function_requests.append(json.loads(request.data))
        return FunctionResponse(HTTPStatus.NO_CONTENT)

    def posted_texts(self) -> list[str]:
        return [request["text"] for request in self.function_requests]

    async def take(self, adapter, text: str) -> str:
        """POST *text* to the listener; the message id of the event it handed the gateway."""
        self.assertEqual(await self.post(self.message(text=text)), 202)
        await asyncio.gather(*list(adapter._background_tasks))
        event = adapter.handle_message.await_args.args[0]
        self.assertEqual(event.text, text)
        return event.message_id

    async def call_in_turn(self, message_id: str, command: str) -> dict:
        """The model's household_forward call, in a turn bound with *message_id*; the tool's result.

        It runs on a thread, as the gateway runs tools, in a context of its own.
        """
        from gateway.session_context import set_session_vars

        def call() -> dict:
            set_session_vars(message_id=message_id)
            return json.loads(self.tools.household_forward({"command": command}))

        return await asyncio.to_thread(contextvars.Context().run, call)

    async def call_outside_any_turn(self, command: str) -> dict:
        """The tool called where no turn bound anything, as from a CLI session; its result."""
        return json.loads(await asyncio.to_thread(contextvars.Context().run, self.tools.household_forward,
                                                  {"command": command}))

    async def test_the_function_gets_the_text_he_sent_not_the_models_copy(self):
        adapter = await self.start_adapter()
        message_id = await self.take(adapter, SENT)
        result = await self.call_in_turn(message_id, MODELS_COPY)
        self.assertEqual(self.posted_texts(), [SENT])
        self.assertNotIn(NOT_FORWARDED, result["summary"])

    async def test_with_no_text_held_for_the_turn_the_forward_refuses_and_posts_nothing(self):
        adapter = await self.start_adapter()
        await self.take(adapter, SENT)
        for label, call in (
            ("a turn bound with no message id", lambda: self.call_in_turn("", SENT)),
            ("a message id the listener never gave", lambda: self.call_in_turn("0" * 16, SENT)),
            ("no turn bound at all", lambda: self.call_outside_any_turn(SENT)),
        ):
            with self.subTest(label):
                result = await call()
                self.assertFalse(result["delivered"])
                self.assertTrue(result["summary"].startswith(NOT_FORWARDED), result["summary"])
        self.assertEqual(self.function_requests, [])

    async def test_two_texts_close_together_each_forward_their_own(self):
        adapter = await self.start_adapter()
        first = await self.take(adapter, SENT)
        await self.call_in_turn(first, SENT_NEXT)
        second = await self.take(adapter, SENT_NEXT)
        await self.call_in_turn(second, SENT)
        self.assertEqual(self.posted_texts(), [SENT, SENT_NEXT])

    async def test_a_turn_whose_text_another_followed_refuses_rather_than_post_the_other(self):
        # Hermes can fold the second text into the first text's turn, or run it as a follow-up
        # that keeps the first text's id: that id then no longer names one text.
        adapter = await self.start_adapter()
        first = await self.take(adapter, SENT)
        second = await self.take(adapter, SENT_NEXT)
        refused = await self.call_in_turn(first, SENT_NEXT)
        self.assertTrue(refused["summary"].startswith(NOT_FORWARDED), refused["summary"])
        self.assertEqual(self.function_requests, [])
        await self.call_in_turn(second, SENT)
        self.assertEqual(self.posted_texts(), [SENT_NEXT])
