"""The gateway client against a stand-in gateway, through Hermes's own discovery and client code.

The stand-in is a control socket and a WebSocket server this test starts under a temporary
home, answering as Hermes's gateway does (`gateway/control_socket.py`, `gateway/run_api.py`)
and recording every request. No live gateway is reached. A second class pins the shape of
every Hermes name the client calls, so a Hermes upgrade that moves one fails here and not at
the Mac.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import os
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import hermes_is_importable, hermes_is_required, plugin_module

client_module = plugin_module("gateway_session_client")

ANSWER = "Use the main branch"
INSTANCE_ID = "instance-stand-in"
PROTOCOL = "hermes-gateway-v1"
SESSION_ID = "local-0123456789abcdef"
TICKET_PREFIX = "hermes-gateway-ticket."
NEEDS_HERMES = unittest.skipUnless(hermes_is_importable() or hermes_is_required(),
                                   "needs Hermes's interpreter (hermes_cli, websockets)")


def clarify_prompt(prompt_id: str = "clarify-1", question: str = "Which branch?", choices: list | None = None) -> dict:
    return {"kind": "clarify", "prompt_id": prompt_id, "execution_generation": 2, "question": question,
            "choices": choices or [], "multi_select": False}


def approval_prompt() -> dict:
    return {"kind": "approval", "prompt_id": "approval-1", "execution_generation": 2, "command": "make test",
            "description": "", "choices": ["once", "deny", "session", "always"]}


class StandInGateway:
    """A gateway's control socket and its WebSocket, as Hermes's client meets them."""

    def __init__(self, home: Path, profile_ids: dict[Path, str], prompts: list[dict]):
        self.home = home
        self.profile_ids = profile_ids
        self.answers: dict[str, dict] = {
            "session.resume": {"session_id": SESSION_ID, "execution_generation": 3, "prompts": prompts,
                               "messages": []},
            "clarify.respond": {"status": "resolved", "prompt_id": "clarify-1"},
            "approval.respond": {"status": "resolved", "prompt_id": "approval-1"},
            "session.interrupt": {"execution_state": "idle"},
        }
        self.refusals: dict[str, str] = {}
        # Prompt lists the attaches show in turn, before the standing ones: a prompt recorded late.
        self.prompts_in_turn: list[list[dict]] = []
        self.origins: list[str | None] = []
        self.paths: list[str] = []
        self.requests: list[tuple[str, dict]] = []
        self.ticket_requests: list[dict] = []
        self.unredeemed: set[str] = set()
        self.redeemed: list[str] = []

    async def start(self) -> None:
        from websockets.asyncio.server import serve

        self.web_server = await serve(self.serve_socket, "127.0.0.1", 0, select_subprotocol=self.select,
                                      process_request=self.check_request)
        port = self.web_server.sockets[0].getsockname()[1]
        self.origin = f"http://127.0.0.1:{port}"
        socket_path = self.home / "gateway.sock"
        self.control_server = await asyncio.start_unix_server(self.answer_control, path=str(socket_path))
        socket_path.chmod(0o600)

    async def stop(self) -> None:
        self.control_server.close()
        await self.control_server.wait_closed()
        self.web_server.close()
        await self.web_server.wait_closed()

    async def answer_control(self, reader, writer) -> None:
        request = json.loads(await reader.readline())
        if request["verb"] == "identify":
            result = {"runtime_protocol": 1, "state": "ready", "capabilities": ["session-authority-v1"],
                      "authority_epoch": 1, "instance_id": INSTANCE_ID, "api_origin": self.origin,
                      "supervisor": "none",
                      "served_profiles": [{"home": str(home), "profile_id": profile_id}
                                          for home, profile_id in self.profile_ids.items()]}
        else:
            params = request["params"]
            self.ticket_requests.append(params)
            ticket = secrets.token_urlsafe(16)
            self.unredeemed.add(ticket)
            result = {"ticket": ticket, "expires_in_seconds": 30, "instance_id": INSTANCE_ID,
                      "profile_id": params["profile_id"], "runtime_protocol": 1}
        writer.write(json.dumps({"ok": True, "protocol": 1, "id": request["id"], "result": result}).encode() + b"\n")
        await writer.drain()
        writer.close()

    def check_request(self, connection, request):
        self.paths.append(request.path)
        self.origins.append(request.headers.get("Origin"))
        return None if request.path == "/api/ws" else connection.respond(404, "")

    def select(self, connection, offered):
        tickets = [name[len(TICKET_PREFIX):] for name in offered if name.startswith(TICKET_PREFIX)]
        if PROTOCOL not in offered or len(tickets) != 1 or tickets[0] not in self.unredeemed:
            return None
        self.unredeemed.discard(tickets[0])
        self.redeemed.append(tickets[0])
        return PROTOCOL

    async def serve_socket(self, connection) -> None:
        async for raw in connection:
            frame = json.loads(raw)
            method, params = frame["method"], frame.get("params", {})
            self.requests.append((method, params))
            if method in self.refusals or method not in self.answers:
                reason = self.refusals.get(method, "unknown_method")
                reply = {"jsonrpc": "2.0", "id": frame["id"], "error": {"code": 4001, "message": reason}}
            elif method == "session.resume" and self.prompts_in_turn:
                result = {**self.answers[method], "prompts": self.prompts_in_turn.pop(0)}
                reply = {"jsonrpc": "2.0", "id": frame["id"], "result": result}
            else:
                reply = {"jsonrpc": "2.0", "id": frame["id"], "result": self.answers[method]}
            await connection.send(json.dumps(reply))

    def methods(self) -> list[str]:
        return [method for method, _ in self.requests]


@NEEDS_HERMES
class StandInGatewayTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.texting_home = self.root / "profiles/imessage"
        self.texting_home.mkdir(parents=True, mode=0o700)
        # The texting profile's home, as the gateway gives it to the plugin. The default
        # profile's home is the test's root, handed to the client directly: Hermes derives a
        # root from HERMES_HOME, and a temporary directory under ~/.hermes (as the scratch
        # directory is on the Mac) would derive the real one and reach the live gateway.
        environment = mock.patch.dict(os.environ, {"HERMES_HOME": str(self.texting_home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.default_profile_id = f"profile-id-of-{self.root.name}"
        self.profile_ids = {self.root: self.default_profile_id, self.texting_home: "profile-id-of-imessage"}
        self.client = client_module.GatewaySessionClient(find_endpoint=self.find_endpoint,
                                                         prompt_wait_delays=(0, 0, 0))
        # Anything here that would derive a real profile home, or start a gateway, fails loudly instead.
        for target in ("hermes_cli.profiles.get_profile_dir", "hermes_cli.gateway_runtime.ensure_gateway_runtime"):
            refused = mock.patch(target, side_effect=AssertionError(f"{target} must not run in this suite"))
            refused.start()
            self.addCleanup(refused.stop)

    def home_of(self, profile: str) -> Path:
        """The stand-in's profile homes: a name that is not one of them is refused as Hermes refuses it."""
        homes = {"default": self.root, "imessage": self.texting_home}
        if profile not in homes:
            raise ValueError("not a profile name")
        return homes[profile]

    def find_endpoint(self, profile: str):
        return client_module.find_hermes_endpoint(profile, profile_home=self.home_of)

    async def start_gateway(self, prompts: list[dict]) -> StandInGateway:
        gateway = StandInGateway(self.root, self.profile_ids, prompts)
        await gateway.start()
        self.addAsyncCleanup(gateway.stop)
        return gateway

    async def act(self, action, profile: str = "default"):
        target = client_module.SessionTarget(profile=profile, session_id=SESSION_ID)
        return await asyncio.to_thread(self.client.act, target, action)

    async def read(self, kind: str = "clarify", numbered: frozenset = frozenset()):
        target = client_module.SessionTarget(profile="default", session_id=SESSION_ID)
        return await asyncio.to_thread(self.client.read_new_prompt, target, kind, numbered)

    async def test_an_answer_reaches_the_session_through_hermess_own_client(self):
        gateway = await self.start_gateway([approval_prompt(), clarify_prompt()])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result, client_module.ActionResult(client_module.Outcome.DONE))
        self.assertEqual(gateway.requests, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("clarify.respond", {"session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "clarify-1",
                                 "answer": ANSWER}),
        ])
        self.assertEqual((gateway.paths, gateway.origins), (["/api/ws"], [None]))
        self.assertEqual(len(gateway.redeemed), 1)

    async def test_the_ticket_names_the_sessions_own_profile_and_asks_for_no_wider_reach(self):
        gateway = await self.start_gateway([clarify_prompt()])
        await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(gateway.ticket_requests, [
            {"profile_id": self.default_profile_id, "instance_id": INSTANCE_ID, "purpose": "interactive"}])

    async def test_yes_approves_once_and_no_denies(self):
        for approve, choice in ((True, "once"), (False, "deny")):
            with self.subTest(approve=approve):
                gateway = await self.start_gateway([approval_prompt()])
                result = await self.act(client_module.AnswerApproval(prompt_id="approval-1", approve=approve))
                self.assertEqual(result.outcome, client_module.Outcome.DONE)
                self.assertEqual(gateway.requests[-1], ("approval.respond", {
                    "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-1",
                    "choice": choice}))
                await gateway.stop()
                (self.root / "gateway.sock").unlink(missing_ok=True)

    async def test_stop_interrupts_the_current_turn(self):
        gateway = await self.start_gateway([])
        result = await self.act(client_module.StopTurn())
        self.assertEqual(result.outcome, client_module.Outcome.DONE)
        self.assertEqual(gateway.requests[-1], ("session.interrupt", {"session_id": SESSION_ID,
                                                                      "execution_generation": 3}))

    async def test_an_attach_with_no_open_question_sends_nothing_more(self):
        gateway = await self.start_gateway([approval_prompt()])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods(), ["session.resume"])

    # --- the listener reads a new prompt's own copy from the session -------------------

    async def test_a_new_prompt_is_read_through_hermess_own_client_in_its_own_words(self):
        gateway = await self.start_gateway([approval_prompt(), clarify_prompt("clarify-4", "Main or staging?",
                                                                              ["main", "staging"])])
        read = await self.read()
        self.assertEqual(read.prompt, client_module.GatewayPrompt(prompt_id="clarify-4", text="Main or staging?",
                                                                  choices=("main", "staging")))
        self.assertEqual(gateway.requests, [("session.resume", {"session_id": SESSION_ID, "omit_messages": True})])
        self.assertEqual(gateway.ticket_requests, [
            {"profile_id": self.default_profile_id, "instance_id": INSTANCE_ID, "purpose": "interactive"}])

    async def test_a_prompt_recorded_after_the_event_is_waited_for_on_one_connection(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-6")])
        gateway.prompts_in_turn = [[], [approval_prompt()]]
        read = await self.read()
        self.assertEqual(read.prompt.prompt_id, "clarify-6")
        self.assertEqual(gateway.methods(), ["session.resume"] * 3)
        self.assertEqual((gateway.paths, len(gateway.redeemed)), (["/api/ws"], 1))

    async def test_a_read_that_finds_no_new_prompt_gives_none_after_its_bounded_wait(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-1")])
        read = await self.read(numbered=frozenset({"clarify-1"}))
        self.assertEqual(read, client_module.PromptRead(None, client_module.NO_OPEN_PROMPT))
        self.assertEqual(gateway.methods(), ["session.resume"] * 4)

    # --- a reply settles the recorded prompt and no other ------------------------------

    async def test_the_answer_goes_to_the_recorded_prompt_while_another_of_its_kind_is_open(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-2", "Which file?"), clarify_prompt("clarify-1")])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.DONE)
        self.assertEqual(gateway.requests[-1], ("clarify.respond", {
            "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "clarify-1", "answer": ANSWER}))

    async def test_a_recorded_prompt_no_longer_open_gets_nothing_sent(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-2", "Which file?")])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_a_gateway_refusal_fails_with_its_bounded_code(self):
        gateway = await self.start_gateway([clarify_prompt()])
        gateway.refusals["session.resume"] = "permission_denied"
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result, client_module.ActionResult(client_module.Outcome.FAILED,
                                                            "GatewayRPCError: permission_denied"))
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_with_no_gateway_listening_it_fails_and_starts_nothing(self):
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.FAILED)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["profiles"])

    async def test_a_name_that_is_no_profile_fails_before_any_socket(self):
        gateway = await self.start_gateway([clarify_prompt()])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER), profile="../escape")
        self.assertEqual(result.outcome, client_module.Outcome.FAILED)
        self.assertEqual((gateway.ticket_requests, gateway.requests), ([], []))


@NEEDS_HERMES
class HermesNamesTest(unittest.TestCase):
    """Every Hermes name the client calls exists, with the shape it is called with."""

    def test_discovery_and_its_endpoint(self):
        from hermes_cli.gateway_runtime import GatewayEndpoint, attachable, discover_gateway_endpoint
        from hermes_cli.gateway_runtime_discovery import DiscoveryError

        self.assertEqual(list(inspect.signature(discover_gateway_endpoint).parameters)[0], "profile_home")
        self.assertEqual(list(inspect.signature(attachable).parameters), ["result"])
        fields = {field.name for field in dataclasses.fields(GatewayEndpoint)}
        self.assertLessEqual({"api_origin", "control_home", "instance_id", "profile_id"}, fields)
        self.assertTrue(GatewayEndpoint.__dataclass_params__.frozen)
        self.assertTrue(issubclass(DiscoveryError, ValueError))

    def test_the_client_and_its_errors(self):
        from hermes_cli.gateway_client import GatewayClient, GatewayClientError, GatewayRPCError, connect_gateway

        self.assertIn("endpoint", inspect.signature(connect_gateway).parameters)
        self.assertTrue(inspect.isasyncgenfunction(inspect.unwrap(connect_gateway)))
        rpc = inspect.signature(GatewayClient.rpc).parameters
        self.assertEqual(list(rpc)[:2], ["self", "method"])
        self.assertEqual(rpc["params"].kind, inspect.Parameter.VAR_KEYWORD)
        self.assertTrue(issubclass(GatewayClientError, ValueError))
        self.assertTrue(issubclass(GatewayRPCError, GatewayClientError))

    def test_the_profile_name_to_home(self):
        from hermes_cli.profiles import get_profile_dir

        self.assertEqual(list(inspect.signature(get_profile_dir).parameters), ["name"])
        with self.assertRaises(ValueError):
            get_profile_dir("../escape")

    def test_the_attachs_prompts_are_hermess_redacted_display_copies(self):
        # The words texted are the attach's: Hermes force-redacts them when it records the prompt.
        # Read as source, not imported: gateway.run is the gateway's own entry module.
        from importlib.util import find_spec

        controls = Path(find_spec("gateway.session_pending_controls").origin).read_text(encoding="utf-8")
        for redacted in ("'command': _redact_approval_command(data.get('command', ''))",
                         '"question": _redact_approval_command(entry.question)',
                         '"choices": [_redact_approval_command(c) for c in entry.choices or []]'):
            with self.subTest(redacted=redacted):
                self.assertIn(redacted, controls)
        run = Path(find_spec("gateway.run").origin).read_text(encoding="utf-8")
        definition = run[run.index("def _redact_approval_command("):]
        self.assertIn("return redact_approval_display(cmd, force=True)", definition[:definition.index("\ndef ")])

    def test_the_gateway_takes_each_request_exactly_as_the_client_sends_it(self):
        from tui_gateway.contracts import CANONICAL_METHODS
        from tui_gateway.contracts.registry import canonical_param_problems

        ids = {"session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-1"}
        sent = {
            "session.resume": {"session_id": SESSION_ID, "omit_messages": True},
            "clarify.respond": {**ids, "answer": ANSWER},
            "approval.respond": {**ids, "choice": "once"},
            "session.interrupt": {"session_id": SESSION_ID, "execution_generation": 2},
        }
        self.assertEqual(set(sent), client_module.ALLOWED_METHODS)
        for method, params in sent.items():
            with self.subTest(method=method):
                self.assertEqual(canonical_param_problems(CANONICAL_METHODS[method], params), [])
                self.assertNotEqual(canonical_param_problems(CANONICAL_METHODS[method], {**params, "x": 1}), [])


if __name__ == "__main__":
    unittest.main()
