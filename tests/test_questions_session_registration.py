"""`imessage-questions` registered as Hermes registers it: `/text` and the session events over real HTTP.

Under Hermes's own interpreter: registration reads the secret through Hermes's scoped reader,
and the command is called through Hermes's own `invoke_plugin_command`, with the keywords a
gateway-hosted session passes. Every post goes to a stand-in listener on an ephemeral loopback
port; the default port is moved off 8645 for the whole test, so a slip reaches nothing live.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import socket
import threading
import time
import unittest
from collections.abc import Callable
from unittest import mock

from support import (
    hermes_is_importable,
    hermes_is_required,
    questions_plugin_module,
    questions_plugin_package,
)
from test_questions_registration import HookContext
from test_session_route import SessionHarness

COMMAND = "rm -rf build/*.o && git push --force"
LABEL_FOLDER = "/Users/someone/Projects/dotfiles"
QUESTION = "Which branch should the fix land on?"
QUESTION_SECRET = "q" * 40
SESSION_ID = "local-0123456789abcdef"
WAIT_SECONDS = 10
ON_CHOICES = "Texts are on for this session: a text can pick one of a question's choices, never send words."
ON_WORDS = "Texts are on for this session: a text can pick one of a question's choices or answer in words."


def unused_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class EventListener:
    """A loopback stand-in for the listener's session route: records each event, and can hold its answer."""

    def __init__(self, status: int = 202):
        self.events: list[dict] = []
        self.headers: list[dict] = []
        self.release = threading.Event()
        self.release.set()
        self.arrived = threading.Condition()
        stand_in = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 -- http.server's naming
                length = int(self.headers.get("Content-Length") or 0)
                with stand_in.arrived:
                    stand_in.events.append({"path": self.path, **json.loads(self.rfile.read(length))})
                    stand_in.headers.append(dict(self.headers.items()))
                    stand_in.arrived.notify_all()
                stand_in.release.wait(WAIT_SECONDS)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_: object) -> None:
                """Keep the stand-in quiet: the test reads `events`, not stderr."""

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def wait_for(self, count: int) -> list[dict]:
        """The events once there are *count* of them, or as many as arrived in time."""
        with self.arrived:
            self.arrived.wait_for(lambda: len(self.events) >= count, timeout=WAIT_SECONDS)
            return list(self.events)

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(hermes_is_importable() or hermes_is_required(), "needs Hermes's interpreter (gateway)")
class SessionCommandsRegisteredTest(unittest.TestCase):
    def setUp(self):
        settings_module = questions_plugin_module("settings")
        nothing_live = mock.patch.object(settings_module, "DEFAULT_PORT", unused_port())
        nothing_live.start()
        self.addCleanup(nothing_live.stop)
        secret = mock.patch.dict(os.environ, {"IMESSAGE_QUESTIONS_SECRET": QUESTION_SECRET})
        secret.start()
        self.addCleanup(secret.stop)
        self.listener = EventListener()
        self.addCleanup(self.listener.close)
        self.context = HookContext(saved={"delay_seconds": 600, "port": self.listener.port}, workspace=LABEL_FOLDER)
        self.context.profile_name = "coder"
        questions_plugin_package().register(self.context)
        self.switched_on: set[str] = set()
        self.addCleanup(self.unload)

    def unload(self) -> None:
        """Unload the plugin, then wait for its session_off posts so none races the listener's close."""
        expected = len(self.listener.events) + len(self.switched_on)
        for unload in self.context.unload_callbacks:
            unload()
        self.switched_on.clear()
        self.listener.wait_for(expected)

    def text(self, arguments: str, session_id: str = SESSION_ID, platform: str = "local") -> str:
        """Type `/text <arguments>` as a gateway-hosted session's command reaches a plugin."""
        from hermes_cli.plugin_command_dispatch import invoke_plugin_command

        reply = invoke_plugin_command(self.context.commands["text"], arguments, source=None, session_id=session_id,
                                      session_key="agent:main:local:dm:someone", platform=platform)
        if reply in (ON_CHOICES, ON_WORDS):
            self.switched_on.add(session_id)
        return reply

    def hook(self, name: str) -> Callable[..., None]:
        return self.context.hooks[name]

    def request(self, **overrides: object) -> None:
        self.hook("on_human_input_request")(**{
            "kind": "clarify", "platform": "local", "prompt": QUESTION, "request_id": "request-0001",
            "session_id": SESSION_ID, "session_key": "agent:main:local:dm:someone", **overrides})

    def test_text_is_not_one_of_hermess_own_commands_so_it_registers(self):
        from hermes_cli import commands

        self.assertIsNone(commands.resolve_command("text"))
        retired = getattr(commands, "retired_command", None)  # v0.23.6 refuses a retired name too
        if retired is not None:
            self.assertIsNone(retired("text"))

    def test_text_on_posts_the_session_with_its_profile_and_folder_and_switches_it_on(self):
        self.assertEqual(self.text("on"), ON_CHOICES)
        (event,) = self.listener.wait_for(1)
        self.assertEqual(event, {"path": "/imessage/session", "event": "session_on", "session_id": SESSION_ID,
                                 "profile": "coder", "label": "dotfiles", "answers": "choices"})
        self.assertEqual(self.listener.headers[0]["X-Hermes-Secret"], QUESTION_SECRET)
        self.assertEqual(self.text(""), ON_CHOICES)

    def test_text_on_words_posts_the_words_mode_and_the_command_says_how_to_type_it(self):
        self.assertEqual(self.text("on words"), ON_WORDS)
        (event,) = self.listener.wait_for(1)
        self.assertEqual(event["answers"], "words")
        self.assertEqual(self.text(""), ON_WORDS)
        registration = questions_plugin_module("registration")
        self.assertEqual(registration.COMMAND_ARGUMENTS_HINT, "[on|on words|off]")
        self.assertIn("/text on words", registration.COMMAND_DESCRIPTION)

    def test_a_switched_on_sessions_question_is_posted_at_once_without_holding_the_agents_thread(self):
        self.text("on")
        self.listener.release.clear()  # the listener holds its answer, as it does until imsg has sent
        started = time.monotonic()
        self.request()
        self.request(kind="approval", prompt=COMMAND, request_id="request-0002")
        self.assertLess(time.monotonic() - started, 1)
        events = self.listener.wait_for(2)
        self.assertEqual(events[1], {"path": "/imessage/session", "event": "prompt_opened", "session_id": SESSION_ID,
                                     "request_id": "request-0001", "kind": "question", "text": QUESTION})
        self.listener.release.set()
        events = self.listener.wait_for(3)
        self.assertEqual((events[2]["kind"], events[2]["text"]), ("approval", COMMAND))

    def test_the_wait_ending_posts_the_close_after_the_open(self):
        self.text("on")
        self.request()
        self.hook("on_human_input_resolved")(kind="clarify", outcome="submitted", request_id="request-0001",
                                             session_id=SESSION_ID)
        events = self.listener.wait_for(3)
        self.assertEqual([event["event"] for event in events], ["session_on", "prompt_opened", "prompt_closed"])

    def test_the_session_ending_posts_session_off(self):
        self.text("on")
        self.hook("on_session_finalize")(session_id=SESSION_ID, platform="local", reason="tui_close")
        self.switched_on.discard(SESSION_ID)
        events = self.listener.wait_for(2)
        self.assertEqual(events[1], {"path": "/imessage/session", "event": "session_off", "session_id": SESSION_ID})
        self.assertEqual(self.text(""), "Texts are off for this session.")

    def test_unloading_the_plugin_posts_session_off_for_each_switched_on_session(self):
        self.text("on")
        self.text("on", session_id="local-another")
        self.unload()
        events = self.listener.wait_for(4)
        self.assertEqual(sorted(event["session_id"] for event in events if event["event"] == "session_off"),
                         [SESSION_ID, "local-another"])

    def test_a_session_not_switched_on_posts_no_session_event(self):
        before = set(threading.enumerate())
        self.request()
        self.request(kind="approval", prompt=COMMAND, request_id="request-0002")
        (timer,) = set(threading.enumerate()) - before  # the question's delay, as before; the approval waits on nothing
        self.assertIsInstance(timer, threading.Timer)
        time.sleep(0.3)
        self.assertEqual(self.listener.events, [])


class ThroughBothPluginsTest(SessionHarness):
    """`/text` and a switched-on session's prompts, through the real listener to the stand-in imsg."""

    def setUp(self):
        super().setUp()
        secret = mock.patch.dict(os.environ, {"IMESSAGE_QUESTIONS_SECRET": QUESTION_SECRET})
        secret.start()
        self.addCleanup(secret.stop)
        self.context = HookContext(saved={"delay_seconds": 600, "port": self.port}, workspace=LABEL_FOLDER)
        self.context.profile_name = "coder"
        questions_plugin_package().register(self.context)
        self.addCleanup(lambda: [unload() for unload in self.context.unload_callbacks])

    async def text(self, arguments: str) -> str:
        """`/text <arguments>` off the event loop, which the listener answering it runs on."""
        from hermes_cli.plugin_command_dispatch import invoke_plugin_command

        return await asyncio.to_thread(invoke_plugin_command, self.context.commands["text"], arguments, source=None,
                                       session_id=SESSION_ID, session_key="agent:main:local:dm:someone",
                                       platform="local")

    async def until(self, condition: Callable[[], bool]) -> None:
        for _ in range(int(WAIT_SECONDS / 0.05)):
            if condition():
                return
            await asyncio.sleep(0.05)
        self.fail("the listener never got there")

    def ask(self, **overrides: object) -> None:
        self.context.hooks["on_human_input_request"](**{
            "kind": "clarify", "platform": "local", "prompt": QUESTION, "request_id": "request-0001",
            "session_id": SESSION_ID, **overrides})

    async def test_a_switched_on_sessions_question_and_approval_are_texted_at_once_with_their_numbers(self):
        await self.start_adapter()
        self.assertEqual(await self.text("on"), ON_CHOICES)
        (session,) = self.board.sessions()
        self.assertEqual((session.session_id, session.profile, session.label), (SESSION_ID, "coder", "dotfiles"))
        self.gateway_holds("question", QUESTION)
        self.gateway_holds("approval", COMMAND)
        self.ask()
        self.ask(kind="approval", prompt=COMMAND, request_id="request-0002")
        await self.until(lambda: len(self.imsg_calls()) == 2)
        question, approval = self.board.prompts_of(SESSION_ID)
        choices = self.session_board.AnswerMode.CHOICES
        self.assertEqual(self.sent_texts(), [self.session_text.compose_prompt_text(question, "dotfiles", choices),
                                             self.session_text.compose_prompt_text(approval, "dotfiles", choices)])
        self.assertEqual((question.text, approval.text), (QUESTION, COMMAND))
        for request_id in ("request-0001", "request-0002"):
            self.context.hooks["on_human_input_resolved"](request_id=request_id, outcome="submitted",
                                                         session_id=SESSION_ID)
        await self.until(lambda: self.board.prompts_of(SESSION_ID) == ())
        self.assertEqual(await self.text("off"), "Texts are off for this session (the listener answered 202).")
        self.assertEqual(self.board.sessions(), ())

    async def test_the_mode_typed_at_the_mac_reaches_the_board_and_typed_again_replaces_it(self):
        await self.start_adapter()
        self.assertEqual(await self.text("on words"), ON_WORDS)
        (words,) = self.board.sessions()
        self.assertEqual(await self.text("on"), ON_CHOICES)
        (choices,) = self.board.sessions()
        self.assertEqual((words.answers, choices.answers),
                         (self.session_board.AnswerMode.WORDS, self.session_board.AnswerMode.CHOICES))
        self.assertEqual(words.number, choices.number)

    async def test_with_session_control_off_text_on_says_so_and_the_session_stays_off(self):
        with mock.patch.dict(os.environ, {"IMESSAGE_SHORTCUTS_SESSION_CONTROL": ""}):
            await self.start_adapter()
            with self.assertLogs("imessage_questions", level="WARNING"):
                reply = await self.text("on")
        self.assertEqual(reply, "Texts stay off for this session: session control is off in the texting profile "
                                "(the listener answered 404).")
        self.assertEqual(await self.text(""), "Texts are off for this session.")


if __name__ == "__main__":
    unittest.main()
