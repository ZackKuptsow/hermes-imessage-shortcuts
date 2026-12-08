"""The one module that speaks to the gateway: a closed list of methods, driven against a stand-in.

These run under any Python: the gateway's discovery and its client are stood in for here,
and `test_session_gateway_stand_in.py` drives Hermes's own client against a stand-in gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import unittest
from pathlib import Path

from support import PLUGIN_DIRECTORY, plugin_module

client_module = plugin_module("gateway_session_client")

ANSWER = "Use the main branch"
ENDPOINT = object()
GENERATION = 4
PROFILE = "default"
SESSION_ID = "local-0123456789abcdef"
TARGET = client_module.SessionTarget(profile=PROFILE, session_id=SESSION_ID)
FORBIDDEN_METHODS = ("prompt.submit", "session.steer", "session.redirect", "session.create")


def clarify(prompt_id: str = "clarify-1", generation: int = GENERATION) -> dict:
    return {"kind": "clarify", "prompt_id": prompt_id, "execution_generation": generation,
            "question": "Which branch?", "choices": [], "multi_select": False}


def approval(prompt_id: str = "approval-1", generation: int = GENERATION) -> dict:
    return {"kind": "approval", "prompt_id": prompt_id, "execution_generation": generation,
            "command": "make test", "description": "", "choices": ["once", "deny", "session", "always"]}


class FakeRpcError(ValueError):
    """Stands in for Hermes's GatewayRPCError: a ValueError whose text is a bounded reason code."""


class FakeGateway:
    """Stands in for discovery and the gateway client: records every request, answers as scripted."""

    def __init__(self, prompts: list[dict] | None = None, respond_status: str = "resolved"):
        self.calls: list[tuple[str, dict]] = []
        self.connected_to: list[object] = []
        self.found_for: list[str] = []
        self.answers = {
            "session.resume": {"session_id": SESSION_ID, "execution_generation": GENERATION + 1,
                               "prompts": prompts if prompts is not None else [], "messages": []},
            "clarify.respond": {"status": respond_status, "prompt_id": "x"},
            "approval.respond": {"status": respond_status, "prompt_id": "x"},
            "session.interrupt": {"execution_state": "idle"},
        }
        self.raise_on: dict[str, Exception] = {}
        self.find_raises: Exception | None = None
        self.connect_raises: Exception | None = None

    def find_endpoint(self, profile: str) -> object:
        self.found_for.append(profile)
        if self.find_raises is not None:
            raise self.find_raises
        return ENDPOINT

    @contextlib.asynccontextmanager
    async def connect(self, endpoint: object):
        self.connected_to.append(endpoint)
        if self.connect_raises is not None:
            raise self.connect_raises
        yield self

    async def rpc(self, method: str, **params: object) -> dict:
        self.calls.append((method, params))
        if method in self.raise_on:
            raise self.raise_on[method]
        return self.answers[method]

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    def client(self):
        return client_module.GatewaySessionClient(find_endpoint=self.find_endpoint, connect=self.connect)


class ActTest(unittest.TestCase):
    def act(self, gateway: FakeGateway, action):
        return gateway.client().act(TARGET, action)

    # --- what each command sends ---------------------------------------------------------

    def test_an_answer_attaches_then_answers_the_one_open_question_with_its_ids(self):
        gateway = FakeGateway([approval(), clarify("clarify-7", generation=3)])
        result = self.act(gateway, client_module.AnswerQuestion(words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.DONE)
        self.assertEqual(gateway.found_for, [PROFILE])
        self.assertEqual(gateway.connected_to, [ENDPOINT])
        self.assertEqual(gateway.calls, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("clarify.respond", {"session_id": SESSION_ID, "execution_generation": 3, "prompt_id": "clarify-7",
                                 "answer": ANSWER}),
        ])

    def test_yes_approves_once_and_no_denies_never_anything_wider(self):
        for approve, choice in ((True, "once"), (False, "deny")):
            with self.subTest(approve=approve):
                gateway = FakeGateway([clarify(), approval("approval-9", generation=2)])
                result = self.act(gateway, client_module.AnswerApproval(approve=approve))
                self.assertEqual(result.outcome, client_module.Outcome.DONE)
                self.assertEqual(gateway.calls[1], ("approval.respond", {
                    "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-9", "choice": choice}))
                self.assertEqual(len(gateway.calls), 2)

    def test_stop_attaches_then_interrupts_the_current_turn(self):
        gateway = FakeGateway([clarify()])
        result = self.act(gateway, client_module.StopTurn())
        self.assertEqual(result.outcome, client_module.Outcome.DONE)
        self.assertEqual(gateway.calls, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("session.interrupt", {"session_id": SESSION_ID, "execution_generation": GENERATION + 1}),
        ])

    # --- the attach must show exactly one prompt of the kind -----------------------------

    def test_with_no_prompt_or_two_of_the_kind_nothing_is_answered(self):
        cases = {
            "no prompt": ([], client_module.AnswerQuestion(words=ANSWER)),
            "only the other kind": ([approval()], client_module.AnswerQuestion(words=ANSWER)),
            "two questions": ([clarify("a"), clarify("b")], client_module.AnswerQuestion(words=ANSWER)),
            "no approval": ([clarify()], client_module.AnswerApproval(approve=True)),
            "two approvals": ([approval("a"), approval("b")], client_module.AnswerApproval(approve=False)),
        }
        for label, (prompts, action) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway(prompts)
                self.assertEqual(self.act(gateway, action).outcome, client_module.Outcome.NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_prompt_without_usable_ids_is_not_answered(self):
        for broken in ({**clarify(), "prompt_id": ""}, {**clarify(), "prompt_id": 7},
                       {**clarify(), "execution_generation": "4"}, {**clarify(), "execution_generation": True}):
            with self.subTest(broken=broken):
                gateway = FakeGateway([broken])
                self.assertEqual(self.act(gateway, client_module.AnswerQuestion(words=ANSWER)).outcome,
                                 client_module.Outcome.NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_prompt_settled_before_the_answer_landed_reads_as_not_open(self):
        gateway = FakeGateway([clarify()], respond_status="already_resolved")
        self.assertEqual(self.act(gateway, client_module.AnswerQuestion(words=ANSWER)).outcome,
                         client_module.Outcome.NOT_OPEN)

    # --- failures ------------------------------------------------------------------------

    def test_no_gateway_to_find_fails_before_any_connection(self):
        for error in (ValueError("invalid profile name"), OSError("no socket"), TimeoutError()):
            with self.subTest(error=type(error).__name__):
                gateway = FakeGateway([clarify()])
                gateway.find_raises = error
                result = self.act(gateway, client_module.AnswerQuestion(words=ANSWER))
                self.assertEqual(result.outcome, client_module.Outcome.FAILED)
                self.assertEqual(gateway.connected_to, [])

    def test_a_refused_or_lost_connection_fails_and_says_why_in_a_bounded_word(self):
        for method in ("session.resume", "clarify.respond"):
            with self.subTest(method=method):
                gateway = FakeGateway([clarify()])
                gateway.raise_on[method] = FakeRpcError("permission_denied")
                result = self.act(gateway, client_module.AnswerQuestion(words=ANSWER))
                self.assertEqual(result.outcome, client_module.Outcome.FAILED)
                self.assertEqual(result.reason, "FakeRpcError: permission_denied")
        gateway = FakeGateway([clarify()])
        gateway.connect_raises = OSError(f"{SESSION_ID} {ANSWER}")
        result = self.act(gateway, client_module.AnswerQuestion(words=ANSWER))
        self.assertEqual((result.outcome, result.reason), (client_module.Outcome.FAILED, "OSError"))

    def test_a_reason_never_carries_free_text(self):
        gateway = FakeGateway([clarify()])
        gateway.raise_on["session.resume"] = FakeRpcError(f"refused {ANSWER} for {SESSION_ID}")
        result = self.act(gateway, client_module.AnswerQuestion(words=ANSWER))
        self.assertEqual(result.reason, "FakeRpcError")

    def test_a_snapshot_with_no_generation_cannot_be_stopped(self):
        gateway = FakeGateway()
        gateway.answers["session.resume"] = {"prompts": []}
        result = self.act(gateway, client_module.StopTurn())
        self.assertEqual(result.outcome, client_module.Outcome.FAILED)
        self.assertEqual(gateway.methods(), ["session.resume"])

    def test_act_runs_off_any_event_loop_it_is_handed_to_from(self):
        async def from_a_loop():
            return await asyncio.to_thread(FakeGateway([clarify()]).client().act, TARGET,
                                           client_module.AnswerQuestion(words=ANSWER))
        self.assertEqual(asyncio.run(from_a_loop()).outcome, client_module.Outcome.DONE)


class ClosedMethodListTest(unittest.TestCase):
    def test_the_closed_list_is_attach_answer_approve_and_interrupt(self):
        self.assertEqual(client_module.ALLOWED_METHODS,
                         frozenset({"session.resume", "clarify.respond", "approval.respond", "session.interrupt"}))
        self.assertEqual(client_module.APPROVAL_CHOICES, frozenset({"once", "deny"}))

    def test_any_other_method_is_refused_before_it_is_sent(self):
        gateway = FakeGateway()
        for method in (*FORBIDDEN_METHODS, "session.active_list", "session.transcript", "session.detach", ""):
            with self.subTest(method=method), self.assertRaises(client_module.MethodRefusedError):
                asyncio.run(client_module.send(gateway, method, session_id=SESSION_ID))
        self.assertEqual(gateway.calls, [])

    def test_an_approval_is_answered_once_or_deny_and_nothing_else(self):
        gateway = FakeGateway()
        for choice in ("session", "always", "ONCE", "", None):
            with self.subTest(choice=choice), self.assertRaises(client_module.MethodRefusedError):
                asyncio.run(client_module.send(gateway, "approval.respond", session_id=SESSION_ID, choice=choice))
        self.assertEqual(gateway.calls, [])

    def test_the_plugins_source_never_names_a_method_that_instructs_or_starts_a_session(self):
        sources = sorted(Path(PLUGIN_DIRECTORY).glob("*.py"))
        self.assertGreater(len(sources), 10)
        for path in sources:
            text = path.read_text(encoding="utf-8")
            for method in FORBIDDEN_METHODS:
                with self.subTest(file=path.name, method=method):
                    self.assertNotIn(method, text)

    def test_the_client_never_asks_for_a_ticket_wider_than_its_profile(self):
        source = (Path(PLUGIN_DIRECTORY) / "gateway_session_client.py").read_text(encoding="utf-8")
        self.assertNotIn("scope", source)
        self.assertNotIn("_session_ticket", source)


if __name__ == "__main__":
    unittest.main()
