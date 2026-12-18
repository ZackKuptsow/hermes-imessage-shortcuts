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
import sys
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


def approval_prompt(choices: tuple[str, ...] = ("once", "deny", "session", "always")) -> dict:
    """An approval as `register` records it: once and deny alone for a command the guard refused."""
    return {"kind": "approval", "prompt_id": "approval-1", "execution_generation": 2, "command": "make test",
            "description": "", "choices": list(choices)}


def batch_questions(*texts: str) -> list[dict]:
    """A batch request's questions as `gateway/session_clarify_batch.py` sends them (`_QUESTION_KEYS`)."""
    return [{"qid": f"q{index}", "question": text, "choices": ["main", "staging"] if index == 0 else [],
             "multi_select": False} for index, text in enumerate(texts or ("Which branch?",))]


class StandInGateway:
    """A gateway's control socket and its WebSocket, as Hermes's client meets them."""

    def __init__(self, home: Path, profile_ids: dict[Path, str], prompts: list[dict]):
        self.home = home
        self.profile_ids = profile_ids
        self.answers: dict[str, dict] = {
            "session.resume": {"session_id": SESSION_ID, "execution_generation": 3, "prompts": prompts,
                               "messages": [], "running": True,
                               "pending": [{"admission_id": "admission-1", "status": "started", "text": "x"}]},
            "clarify.respond": {"status": "resolved", "prompt_id": "clarify-1"},
            "clarify.lock": {},  # answered by `lock`, from the open requests
            "approval.respond": {"status": "resolved", "prompt_id": "approval-1"},
            # `asdict(SessionHandle)`, as the gateway's `interrupt` answers (`gateway/session_controls.py`).
            "session.interrupt": {"execution_generation": 3, "execution_state": "running"},
        }
        self.refusals: dict[str, str] = {}
        # Prompt lists the attaches show in turn, before the standing ones: a prompt recorded late.
        self.prompts_in_turn: list[list[dict]] = []
        # The owner's open server requests, as `gateway/session_server_requests.py` keeps them
        # (`_Pending`): method, params as sent, and for a batch its qids and the answers locked.
        self.open: dict[str, dict] = {}
        self.settled: dict[str, dict] = {}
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

    def ask(self, request_id: str, method: str, questions: list[dict] | None = None, **params) -> None:
        """Open a server request on the session, as `_ask` does; a `clarify` one is a batch of *questions*."""
        sent = {"session_id": SESSION_ID, **({"questions": questions} if questions is not None else {}), **params}
        self.open[request_id] = {"method": method, "params": sent, "locked": {},
                                 "qids": [question["qid"] for question in questions] if questions else None}

    def open_requests(self) -> list[dict]:
        """`open_requests(events, session_id)`: each waiting request as its frame carried it, plus the locks so far."""
        return [{"id": request_id, "method": pending["method"],
                 "params": {**pending["params"], "answers": dict(pending["locked"])} if pending["locked"]
                 else dict(pending["params"])} for request_id, pending in self.open.items()]

    def lock(self, params: dict, attached: bool) -> dict:
        """`clarify_lock` and `lock_answer`: only a viewer attached to the session may lock; the last lock settles."""
        if set(params) - {"request_id", "question_id", "answer", "profile"}:
            raise ValueError("invalid_params")  # the dispatcher refuses a key ClarifyLockParams does not declare
        request_id, question_id = params.get("request_id"), params.get("question_id")
        if not isinstance(request_id, str) or not request_id or not isinstance(question_id, str) or not question_id:
            raise ValueError("invalid_params")
        pending = self.open.get(request_id)
        if pending is None or pending["qids"] is None or not attached:
            return {"status": "expired"}
        if question_id not in pending["qids"]:
            raise ValueError("invalid_params")
        pending["locked"][question_id] = params.get("answer", "")
        remaining = [qid for qid in pending["qids"] if qid not in pending["locked"]]
        if not remaining:
            self.settled[request_id] = {"answers": self.open.pop(request_id)["locked"], "outcome": "submitted"}
        return {"status": "ok", "remaining": remaining}

    async def serve_socket(self, connection) -> None:
        attached = False  # whether this connection is one of the session's viewers (`may_settle`)
        async for raw in connection:
            frame = json.loads(raw)
            method, params = frame["method"], frame.get("params", {})
            self.requests.append((method, params))
            reply = {"jsonrpc": "2.0", "id": frame["id"]}
            if method in self.refusals or method not in self.answers:
                reason = self.refusals.get(method, "unknown_method")
                reply["error"] = {"code": 4001, "message": reason}
            elif method == "session.resume":
                attached = attached or params.get("session_id") == SESSION_ID
                prompts = self.prompts_in_turn.pop(0) if self.prompts_in_turn else self.answers[method]["prompts"]
                reply["result"] = {**self.answers[method], "prompts": prompts, "open_requests": self.open_requests()}
            elif method == "clarify.lock":
                try:
                    reply["result"] = self.lock(params, attached)
                except ValueError as error:
                    reply["error"] = {"code": 4002, "message": str(error)}
            elif method == "session.interrupt":
                # The turn unwinds: the next attach shows the session no longer running it.
                reply["result"] = self.answers[method]
                self.answers["session.resume"] = {**self.answers["session.resume"], "running": False, "pending": []}
            elif method == "approval.respond" and not self.offers(params):
                # `PendingControls.respond`: a choice the prompt's own choices do not list is refused.
                reply["error"] = {"code": 4002, "message": "invalid_params"}
            else:
                reply["result"] = self.answers[method]
            await connection.send(json.dumps(reply))

    def offers(self, params: dict) -> bool:
        """Whether the open approval *params* names lists the choice they send among its own choices."""
        prompts = self.answers["session.resume"]["prompts"]
        return any(prompt.get("prompt_id") == params.get("prompt_id")
                   and params.get("choice") in prompt.get("choices", ()) for prompt in prompts)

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
                                                         prompt_wait_delays=(0, 0, 0), redact=str.strip,
                                                         stop_wait_delays=(0, 0))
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
        self.assertEqual(result, client_module.ActionResult(client_module.Outcome.TAKEN, answer="resolved"))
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
                self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
                self.assertEqual(gateway.requests[-1], ("approval.respond", {
                    "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-1",
                    "choice": choice}))
                await gateway.stop()
                (self.root / "gateway.sock").unlink(missing_ok=True)

    async def test_yes_on_an_approval_the_guard_refused_sends_nothing_past_the_attach(self):
        gateway = await self.start_gateway([approval_prompt(("once", "deny"))])
        result = await self.act(client_module.AnswerApproval(prompt_id="approval-1", approve=True))
        self.assertEqual(result, client_module.ActionResult(client_module.Outcome.AT_THE_MAC))
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_no_on_an_approval_the_guard_refused_still_denies_it(self):
        gateway = await self.start_gateway([approval_prompt(("once", "deny"))])
        result = await self.act(client_module.AnswerApproval(prompt_id="approval-1", approve=False))
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.requests[-1], ("approval.respond", {
            "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-1", "choice": "deny"}))

    async def test_an_approval_is_read_with_whether_a_text_may_approve_it(self):
        for choices, approvable in ((("once", "deny", "session", "always"), True), (("once", "deny"), False)):
            with self.subTest(choices=choices):
                gateway = await self.start_gateway([approval_prompt(choices)])
                (prompt,) = (await self.read("approval")).prompts
                self.assertEqual(prompt, client_module.GatewayPrompt(prompt_id="approval-1", text="make test",
                                                                     approvable_by_text=approvable))
                await gateway.stop()
                (self.root / "gateway.sock").unlink(missing_ok=True)

    async def test_stop_interrupts_the_current_turn_and_a_later_attach_shows_it_ended(self):
        gateway = await self.start_gateway([])
        result = await self.act(client_module.StopTurn())
        self.assertEqual((result.outcome, result.answer, result.ended, result.turn),
                         (client_module.Outcome.TAKEN, "handle", True, ("admission-1",)))
        self.assertEqual(gateway.requests[1], ("session.interrupt", {"session_id": SESSION_ID,
                                                                     "execution_generation": 3}))
        self.assertEqual(gateway.methods(), ["session.resume", "session.interrupt", "session.resume"])

    async def test_stop_sends_no_interrupt_to_a_session_with_no_running_turn(self):
        gateway = await self.start_gateway([])
        gateway.answers["session.resume"] = {**gateway.answers["session.resume"], "running": False, "pending": []}
        result = await self.act(client_module.StopTurn())
        self.assertEqual(result.outcome, client_module.Outcome.NOTHING_TO_STOP)
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_a_look_attaches_and_sends_nothing_else(self):
        gateway = await self.start_gateway([clarify_prompt()])
        target = client_module.SessionTarget(profile="default", session_id=SESSION_ID)
        look = await asyncio.to_thread(self.client.look, target)
        self.assertEqual(look, client_module.SessionLook(reached=True, running=True, generation=3,
                                                         turn=("admission-1",), open_ids=frozenset({"clarify-1"})))
        self.assertEqual(gateway.methods(), ["session.resume"])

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
        self.assertEqual(read.prompts, (client_module.GatewayPrompt(prompt_id="clarify-4", text="Main or staging?",
                                                                    choices=("main", "staging")),))
        self.assertEqual(gateway.requests, [("session.resume", {"session_id": SESSION_ID, "omit_messages": True})])
        self.assertEqual(gateway.ticket_requests, [
            {"profile_id": self.default_profile_id, "instance_id": INSTANCE_ID, "purpose": "interactive"}])

    async def test_a_prompt_recorded_after_the_event_is_waited_for_on_one_connection(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-6")])
        gateway.prompts_in_turn = [[], [approval_prompt()]]
        (prompt,) = (await self.read()).prompts
        self.assertEqual(prompt.prompt_id, "clarify-6")
        self.assertEqual(gateway.methods(), ["session.resume"] * 3)
        self.assertEqual((gateway.paths, len(gateway.redeemed)), (["/api/ws"], 1))

    async def test_a_read_that_finds_no_new_prompt_gives_none_after_its_bounded_wait(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-1")])
        read = await self.read(numbered=frozenset({"clarify-1"}))
        self.assertEqual(read, client_module.PromptRead((), client_module.NO_OPEN_PROMPT))
        self.assertEqual(gateway.methods(), ["session.resume"] * 4)

    # --- a reply settles the recorded prompt and no other ------------------------------

    async def test_the_answer_goes_to_the_recorded_prompt_while_another_of_its_kind_is_open(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-2", "Which file?"), clarify_prompt("clarify-1")])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.requests[-1], ("clarify.respond", {
            "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "clarify-1", "answer": ANSWER}))

    async def test_a_recorded_prompt_no_longer_open_gets_nothing_sent(self):
        gateway = await self.start_gateway([clarify_prompt("clarify-2", "Which file?")])
        result = await self.act(client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods(), ["session.resume"])

    # --- a batch request: read from open_requests, answered with clarify.lock ------------

    async def test_the_live_shape_is_read_through_hermess_own_client_bound_to_its_request_and_qid(self):
        gateway = await self.start_gateway([])
        gateway.ask("srq-0123456789ab", "clarify", batch_questions(" Which branch? "))
        read = await self.read()
        self.assertEqual(read.prompts, (client_module.GatewayPrompt(
            prompt_id="srq-0123456789ab", text="Which branch?", choices=("main", "staging"), question_id="q0"),))
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_each_answer_locks_its_own_question_and_the_last_lock_settles_the_request(self):
        gateway = await self.start_gateway([])
        gateway.ask("srq-0123456789ab", "clarify", batch_questions("Which branch?", "Which file?"))
        first = await self.act(client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q1",
                                                        words="README.md"))
        again = await self.act(client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q1",
                                                        words="NOTES.md"))
        self.assertEqual((first.outcome, again.outcome), (client_module.Outcome.TAKEN, client_module.Outcome.TAKEN))
        self.assertEqual(list(gateway.open), ["srq-0123456789ab"])  # one question still unanswered
        last = await self.act(client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q0", words=ANSWER))
        self.assertEqual(last.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.settled, {"srq-0123456789ab": {"answers": {"q1": "NOTES.md", "q0": ANSWER},
                                                                "outcome": "submitted"}})
        self.assertEqual(gateway.requests[-1], ("clarify.lock", {"request_id": "srq-0123456789ab",
                                                                 "question_id": "q0", "answer": ANSWER}))
        # A lock that leaves a question unanswered is looked at again; the last lock is not.
        self.assertEqual(gateway.methods(), ["session.resume", "clarify.lock", "session.resume"] * 2
                         + ["session.resume", "clarify.lock"])
        self.assertEqual((first.saved, again.saved, first.remaining), (True, True, ("q0",)))
        late = await self.act(client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q0", words=ANSWER))
        self.assertEqual(late.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods()[-1], "session.resume")

    async def test_the_stand_in_lets_only_an_attached_viewer_lock(self):
        # The source's rule (`may_settle`), shown on the stand-in itself with Hermes's own client.
        gateway = await self.start_gateway([])
        gateway.ask("srq-0123456789ab", "clarify", batch_questions())
        endpoint = await asyncio.to_thread(self.find_endpoint, "default")

        async def lock_without_attaching():
            async with client_module.connect_hermes_gateway(endpoint) as client:
                return await client.rpc("clarify.lock", request_id="srq-0123456789ab", question_id="q0", answer="x")
        # In a thread of its own, as the plugin's client runs: the stand-in serves on this loop.
        self.assertEqual(await asyncio.to_thread(asyncio.run, lock_without_attaching()), {"status": "expired"})
        self.assertEqual((list(gateway.open), gateway.settled), (["srq-0123456789ab"], {}))

    async def test_a_request_withdrawn_before_the_lock_lands_is_refused(self):
        gateway = await self.start_gateway([])
        gateway.ask("srq-0123456789ab", "clarify", batch_questions())
        original = gateway.lock

        def withdrawn_first(params, attached):
            gateway.open.clear()  # the turn timed out between the attach and the lock
            return original(params, attached)
        gateway.lock = withdrawn_first
        result = await self.act(client_module.LockAnswer(request_id="srq-0123456789ab", question_id="q0", words=ANSWER))
        self.assertEqual((result.outcome, result.answer), (client_module.Outcome.REFUSED, "expired"))
        self.assertEqual(gateway.methods(), ["session.resume", "clarify.lock"])

    # --- a pick: the gateway's own choice string, from the same attach ----------------------

    async def test_a_pick_locks_the_gateways_own_choice_string_through_hermess_own_client(self):
        gateway = await self.start_gateway([])
        questions = [{"qid": "q0", "question": "Which branch?", "choices": ["main (Recommended)", "staging"],
                      "multi_select": False}]
        gateway.ask("srq-0123456789ab", "clarify", questions)
        result = await self.act(client_module.LockChoice(request_id="srq-0123456789ab", question_id="q0", choice=1,
                                                         choice_count=2))
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.requests, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("clarify.lock", {"request_id": "srq-0123456789ab", "question_id": "q0", "answer": "main (Recommended)"})])
        self.assertEqual(gateway.settled, {"srq-0123456789ab": {"answers": {"q0": "main (Recommended)"},
                                                                "outcome": "submitted"}})

    async def test_a_pick_answers_a_pending_question_with_its_own_choice_string(self):
        gateway = await self.start_gateway([clarify_prompt(choices=["main", "staging"])])
        result = await self.act(client_module.PickChoice(prompt_id="clarify-1", choice=2, choice_count=2))
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.requests[-1], ("clarify.respond", {
            "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "clarify-1", "answer": "staging"}))

    async def test_a_pick_whose_choices_changed_sends_nothing_past_the_attach(self):
        gateway = await self.start_gateway([clarify_prompt(choices=["main", "staging", "release"])])
        result = await self.act(client_module.PickChoice(prompt_id="clarify-1", choice=2, choice_count=2))
        self.assertEqual(result.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods(), ["session.resume"])

    async def test_sudo_and_secret_requests_are_never_read_or_answered(self):
        gateway = await self.start_gateway([])
        gateway.ask("srq-aaaaaaaaaaaa", "sudo", prompt="Password:")
        gateway.ask("srq-bbbbbbbbbbbb", "secret", prompt="Token:", env_var="X")
        self.assertEqual(await self.read(), client_module.PromptRead((), client_module.NO_OPEN_PROMPT))
        for request_id in ("srq-aaaaaaaaaaaa", "srq-bbbbbbbbbbbb"):
            result = await self.act(client_module.LockAnswer(request_id=request_id, question_id="q0", words="x"))
            self.assertEqual(result.outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(set(gateway.methods()), {"session.resume"})
        self.assertEqual(len(gateway.open), 2)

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
class HermesPickTest(unittest.TestCase):
    """What a pick sends is what Hermes's own clients send for one, and Hermes maps it back to its raw choice."""

    def setUp(self):
        home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        environment = mock.patch.dict(os.environ, {"HERMES_HOME": str(home)})
        environment.start()
        self.addCleanup(environment.stop)
        for target in ("hermes_cli.profiles.get_profile_dir", "hermes_cli.gateway_runtime.ensure_gateway_runtime"):
            refused = mock.patch(target, side_effect=AssertionError(f"{target} must not run in this suite"))
            refused.start()
            self.addCleanup(refused.stop)

    def test_hermess_clients_send_the_choice_string_from_choices_and_one_json_array_for_several(self):
        cli = HermesNamesTest.source("hermes_cli.cli_modal_mixin")
        self.assertIn('self._clarify_batch_lock(state, choices[selected], meta={"kind": "choice"})', cli)
        self.assertIn("json.dumps(selected_choices, ensure_ascii=False)", cli)
        typed = next(source for source in (HermesNamesTest.source(name, missing="") for name in
                                           ("approval.clarify_gateway", "tools.clarify_gateway"))
                     if "def _coerce_text_response_detailed(" in source)
        self.assertIn("coerced = entry.choices[idx] if 0 <= idx < len(entry.choices)", typed)
        self.assertIn("return json.dumps(selected, ensure_ascii=False) if selected else None", typed)
        clarify = HermesNamesTest.source("tools.clarify_tool")
        self.assertIn('"choices": mark_recommended(list(offered)) if offered else None', clarify)

    def test_hermes_maps_a_picked_choice_string_back_to_its_raw_choice(self):
        from tools.clarify_tool import _normalize_questions, _result

        normalized, error = _normalize_questions([
            {"question": "Which branch?", "choices": ["main", "staging"]},
            {"question": "Which checks?", "choices": ["lint", "tests"], "multi_select": True}])
        self.assertIsNone(error)
        first = {"choices": normalized[0]["choices"], "multi_select": False}
        second = {"choices": normalized[1]["choices"], "multi_select": True}
        answers = {"q0": client_module.picked_choice(first, 1, 2), "q1": client_module.picked_choice(second, 2, 2)}
        self.assertEqual(answers, {"q0": "main (Recommended)", "q1": '["tests"]'})
        responses = json.loads(_result(normalized, {"answers": answers, "outcome": "submitted"}))["responses"]
        self.assertEqual([(response["status"], response["user_response"]) for response in responses],
                         [("answered", "main"), ("answered", ["tests"])])


@NEEDS_HERMES
class HermesApprovalChoicesTest(unittest.TestCase):
    """Where an approval's `choices` come from: Hermes's own `register`, on the data its gate builds.

    The attach's `prompts` are `PendingControls.snapshot`'s deep copies of what `register`
    recorded, so `register` decides what a read sees. It is run here on the data the approval
    gate hands the gateway for each case (`tools/approval.py` `_human_decision` at v0.23.1,
    `approval/gate.py` at v0.23.6), with `gateway.run`, the gateway's entry module, stood in
    for by its redaction alone.
    """

    def setUp(self):
        home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        environment = mock.patch.dict(os.environ, {"HERMES_HOME": str(home)})
        environment.start()
        self.addCleanup(environment.stop)
        for target in ("hermes_cli.profiles.get_profile_dir", "hermes_cli.gateway_runtime.ensure_gateway_runtime"):
            refused = mock.patch(target, side_effect=AssertionError(f"{target} must not run in this suite"))
            refused.start()
            self.addCleanup(refused.stop)

    def recorded(self, **flags: object) -> dict:
        """The prompt Hermes's `register` records for an approval carrying *flags*."""
        import threading
        import types

        from gateway.session_pending_controls import PendingControls

        class Events:
            lock = threading.RLock()

            def publish(self, *args, **kwargs):
                pass

        run = types.ModuleType("gateway.run")
        run._redact_approval_command = lambda text: text
        controls = PendingControls(Events())
        with mock.patch.dict(sys.modules, {"gateway.run": run}):
            controls.register(SESSION_ID, "route", 2, {"request_id": "approval-1", "command": "make deploy",
                                                       "description": "flagged", **flags})
        return controls.pending["approval-1"][1]

    def test_only_a_command_the_guard_did_not_refuse_is_recorded_with_session(self):
        unsure = self.recorded(allow_session=True, allow_permanent=True)
        self.assertEqual(unsure["choices"], ["once", "deny", "session", "always"])
        self.assertIs(client_module.may_be_approved_by_text(unsure), True)
        for name, flags in {"refused": {"allow_session": False, "allow_permanent": False, "smart_denied": True},
                            "refused, flags left wide": {"smart_denied": True},
                            "a protected-file write": {"allow_session": False, "allow_permanent": False},
                            "an edit": {"allow_session": False, "allow_permanent": False, "edit": {"path": "x"}}
                            }.items():
            with self.subTest(name):
                prompt = self.recorded(**flags)
                self.assertEqual(prompt["choices"], ["once", "deny"])
                self.assertIs(client_module.may_be_approved_by_text(prompt), False)

    def test_the_prompt_names_no_refusal_beyond_its_choices(self):
        # Nothing but `choices` tells a refused command from another prompt offered only as one run.
        refused = self.recorded(allow_session=False, allow_permanent=False, smart_denied=True)
        protected = self.recorded(allow_session=False, allow_permanent=False)
        self.assertEqual(set(refused), set(protected))
        self.assertNotIn("smart_denied", refused)

    def test_the_gate_marks_a_refused_command_and_withholds_session_and_always(self):
        gate = next(source for source in (HermesNamesTest.source(name, missing="") for name in
                                          ("approval.gate", "tools.approval")) if "def _smart_gate(" in source)
        self.assertIn('data["smart_denied"] = True', gate)
        self.assertIn("if human_present:\n        return None, True", gate)
        self.assertRegex(gate, r'"allow_session": not (smart_denied|one_shot),')
        controls = HermesNamesTest.source("gateway.session_pending_controls")
        self.assertIn("if data.get('allow_session', True) and not data.get('smart_denied', False):", controls)
        self.assertIn("return tuple(deepcopy(prompt) for _, prompt in self.pending.values())", controls)
        self.assertIn("prompts = live.controls.snapshot(", HermesNamesTest.source("gateway.session_authority"))
        self.assertIn("'prompts': list(snapshot.prompts)", HermesNamesTest.source("gateway.session_controls"))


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
            "clarify.lock": {"request_id": "srq-0123456789ab", "question_id": "q0", "answer": ANSWER},
            "approval.respond": {**ids, "choice": "once"},
            "session.interrupt": {"session_id": SESSION_ID, "execution_generation": 2},
        }
        self.assertEqual(set(sent), client_module.ALLOWED_METHODS)
        for method, params in sent.items():
            with self.subTest(method=method):
                self.assertEqual(canonical_param_problems(CANONICAL_METHODS[method], params), [])
                self.assertNotEqual(canonical_param_problems(CANONICAL_METHODS[method], {**params, "x": 1}), [])

    def test_clarify_locks_parameter_names_and_answers_are_hermess_own(self):
        # An upgrade that renames a parameter or a status turns this red, not the phone.
        from tui_gateway.contracts.prompt_voice import ClarifyLockParams, ClarifyLockResult, ClarifyLockStatus

        self.assertLessEqual({"request_id", "question_id", "answer"}, set(ClarifyLockParams.model_fields))
        self.assertEqual({status.value for status in ClarifyLockStatus}, {"ok", "expired"})
        self.assertEqual(client_module.LOCKED_STATUS, ClarifyLockStatus.ok.value)
        self.assertIn("remaining", ClarifyLockResult.model_fields)
        lock = self.source("gateway.session_clarify_lock")
        for line in ("params.get('request_id'), params.get('question_id')", "answer = params.get('answer', '')",
                     "return {'status': 'expired'}", "return {'status': 'ok', 'remaining': remaining}",
                     "return may_settle(authority, actor, session_id, events)"):
            with self.subTest(line=line):
                self.assertIn(line, lock)

    def test_a_batch_is_one_clarify_request_the_attach_lists_under_open_requests(self):
        batch = self.source("gateway.session_clarify_batch")
        self.assertIn('_QUESTION_KEYS = ("qid", "question", "choices", "multi_select")', batch)
        self.assertIn('"clarify", {"questions": wire}', batch)
        self.assertEqual(client_module.HERMES_BATCH_METHOD, "clarify")
        requests = self.source("gateway.session_server_requests")
        self.assertIn('return [{"id": rid, "method": p.method,', requests)
        # The line's end is left open: Hermes v1.0.7 adds a `target` after `replay`, for a request sent to one
        # device. A clarify batch passes none, and its params are built the same way.
        self.assertIn('pending = _Pending(session_id, qids, events, method, {"session_id": session_id, **params}, replay',
                      requests)
        self.assertIn("'open_requests': open_requests(", self.source("gateway.session_controls"))

    def test_a_batchs_words_are_not_force_redacted_so_the_plugin_forces_hermess_own_redaction(self):
        # The clarify tool hands every surface a display copy redacted only while redaction is on
        # (`prose`, no force); the human-input hooks force it. The plugin forces it, as the hooks do.
        clarify = self.source("tools.clarify_tool")
        self.assertIn("for text in (redact_approval_display(t, prose=True) for t in texts):", clarify)
        self.assertIn("reply = callback(shown)", clarify)
        hooks = next(source for source in (self.source(name, missing="") for name in
                                           ("approval.human_input_hooks", "tools.human_input_hooks"))
                     if "def _redacted(" in source)
        self.assertIn("return redact_approval_display(text, force=True)", hooks)
        self.assertEqual(inspect.getsource(client_module.hermes_display_redaction).count(
            "redact_approval_display(text, force=True)"), 1)
        self.assertIs(client_module.DEFAULT_CLIENT._redact, client_module.hermes_display_redaction)

    def test_the_forced_redaction_masks_a_credential_whatever_the_setting(self):
        credential = "x7" * 12
        with mock.patch.dict(os.environ, {"HERMES_REDACT_SECRETS": "false"}):
            shown = client_module.hermes_display_redaction(f"Run it with --password={credential}?")
        self.assertNotIn(credential, shown)
        self.assertTrue(shown.startswith("Run it with --password="))

    @staticmethod
    def source(module: str, missing: str | None = None) -> str:
        """A Hermes module's source, read and not imported (some are the gateway's own entry modules)."""
        from importlib.util import find_spec

        try:
            spec = find_spec(module)
        except ModuleNotFoundError:
            spec = None
        if spec is None or spec.origin is None:
            if missing is None:
                raise AssertionError(f"{module} is not in this Hermes")
            return missing
        return Path(spec.origin).read_text(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
