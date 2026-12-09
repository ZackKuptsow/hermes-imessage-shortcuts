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
BATCH_ID = "srq-0123456789ab"
ENDPOINT = object()
GENERATION = 4
PROFILE = "default"
REDACTED_TEXTS: list[str] = []
SESSION_ID = "local-0123456789abcdef"
TARGET = client_module.SessionTarget(profile=PROFILE, session_id=SESSION_ID)
FORBIDDEN_METHODS = ("prompt.submit", "session.steer", "session.redirect", "session.create")
UNREDACTED = "the-raw-value"


def clarify(prompt_id: str = "clarify-1", generation: int = GENERATION, question: str = "Which branch?",
            choices: list | None = None) -> dict:
    return {"kind": "clarify", "prompt_id": prompt_id, "execution_generation": generation,
            "question": question, "choices": choices if choices is not None else [], "multi_select": False}


def approval(prompt_id: str = "approval-1", generation: int = GENERATION, command: str = "make test") -> dict:
    return {"kind": "approval", "prompt_id": prompt_id, "execution_generation": generation,
            "command": command, "description": "", "choices": ["once", "deny", "session", "always"]}


def clarify_request(request_id: str = BATCH_ID, *questions: tuple[str, list], method: str = "clarify") -> dict:
    """One server request as the attach lists it under open_requests (the shape seen live on 2026-12-08)."""
    asked = questions or (("Which branch?", ["main", "staging"]),)
    wire = [{"qid": f"q{index}", "question": text, "choices": choices, "multi_select": False}
            for index, (text, choices) in enumerate(asked)]
    return {"id": request_id, "method": method, "params": {"questions": wire, "session_id": SESSION_ID}}


def stand_in_redaction(text: str) -> str:
    """Stands in for Hermes's forced display redaction: masks UNREDACTED and marks what it saw."""
    REDACTED_TEXTS.append(text)
    return text.replace(UNREDACTED, "***")


class FakeRpcError(ValueError):
    """Stands in for Hermes's GatewayRPCError: a ValueError whose text is a bounded reason code."""


class FakeGateway:
    """Stands in for discovery and the gateway client: records every request, answers as scripted."""

    def __init__(self, prompts: list[dict] | None = None, respond_status: object = "resolved",
                 open_requests: list[dict] | None = None, running: object = True):
        self.calls: list[tuple[str, dict]] = []
        self.connected_to: list[object] = []
        self.found_for: list[str] = []
        self.answers = {
            "session.resume": {"session_id": SESSION_ID, "execution_generation": GENERATION + 1, "running": running,
                               "prompts": prompts if prompts is not None else [], "messages": [],
                               "open_requests": open_requests if open_requests is not None else []},
            "clarify.respond": {"status": respond_status, "prompt_id": "x"},
            "clarify.lock": {"status": "ok", "remaining": []},
            "approval.respond": {"status": respond_status, "prompt_id": "x"},
            # The gateway's session.interrupt answers with the session's handle (`asdict(SessionHandle)`).
            "session.interrupt": {"execution_generation": GENERATION + 1, "execution_state": "running"},
        }
        self.raise_on: dict[str, Exception] = {}
        self.find_raises: Exception | None = None
        self.connect_raises: Exception | None = None
        # Prompt lists, and open-request lists, the attaches show in turn, before the standing
        # answer: a prompt the gateway records only after the event arrived.
        self.prompts_in_turn: list[list[dict]] = []
        self.requests_in_turn: list[list[dict]] = []
        # Other fields the attaches show in turn (running, generation, pending), over the standing answer.
        self.resume_changes_in_turn: list[dict] = []
        self.on_resume = None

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
        if method == "session.resume":
            if self.on_resume is not None:
                self.on_resume()
            answer = dict(self.answers[method])
            if self.prompts_in_turn:
                answer["prompts"] = self.prompts_in_turn.pop(0)
            if self.requests_in_turn:
                answer["open_requests"] = self.requests_in_turn.pop(0)
            if self.resume_changes_in_turn:
                answer.update(self.resume_changes_in_turn.pop(0))
            return answer
        return self.answers[method]

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    def client(self, prompt_wait_delays: tuple[float, ...] = (), redact=stand_in_redaction,
               stop_wait_delays: tuple[float, ...] = ()):
        return client_module.GatewaySessionClient(find_endpoint=self.find_endpoint, connect=self.connect,
                                                  prompt_wait_delays=prompt_wait_delays, redact=redact,
                                                  stop_wait_delays=stop_wait_delays)


class ActTest(unittest.TestCase):
    def act(self, gateway: FakeGateway, action):
        return gateway.client().act(TARGET, action)

    # --- what each command sends ---------------------------------------------------------

    def test_an_answer_attaches_then_answers_the_recorded_question_with_its_ids(self):
        gateway = FakeGateway([approval(), clarify("clarify-7", generation=3)])
        result = self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-7", words=ANSWER))
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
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
                result = self.act(gateway, client_module.AnswerApproval(prompt_id="approval-9", approve=approve))
                self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
                self.assertEqual(gateway.calls[1], ("approval.respond", {
                    "session_id": SESSION_ID, "execution_generation": 2, "prompt_id": "approval-9", "choice": choice}))
                self.assertEqual(len(gateway.calls), 2)

    def test_stop_attaches_then_interrupts_the_current_turn(self):
        gateway = FakeGateway([clarify()])
        result = self.act(gateway, client_module.StopTurn())
        self.assertEqual(result.outcome, client_module.Outcome.TAKEN)
        self.assertEqual(gateway.calls, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("session.interrupt", {"session_id": SESSION_ID, "execution_generation": GENERATION + 1}),
        ])

    # --- an answer goes only to the prompt the board recorded ----------------------------

    def test_the_recorded_prompt_is_answered_while_another_of_its_kind_is_open(self):
        cases = {
            "question": ([clarify("clarify-2", generation=6), clarify("clarify-1")],
                         client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER), "clarify.respond"),
            "approval": ([approval("approval-1"), approval("approval-2", generation=6)],
                         client_module.AnswerApproval(prompt_id="approval-1", approve=True), "approval.respond"),
        }
        for label, (prompts, action, method) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway(prompts)
                self.assertEqual(self.act(gateway, action).outcome, client_module.Outcome.TAKEN)
                self.assertEqual(gateway.methods(), ["session.resume", method])
                self.assertEqual((gateway.calls[1][1]["prompt_id"], gateway.calls[1][1]["execution_generation"]),
                                 (action.prompt_id, GENERATION))

    def test_with_the_recorded_prompt_no_longer_open_nothing_is_answered(self):
        cases = {
            "no prompt": ([], client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)),
            "only the other kind": ([approval()], client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)),
            "only a later question": ([clarify("clarify-2")],
                                      client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)),
            "its id under the other kind": ([approval("clarify-1")],
                                            client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)),
            "no approval": ([clarify()], client_module.AnswerApproval(prompt_id="approval-1", approve=True)),
            "only a later approval": ([approval("approval-2")],
                                      client_module.AnswerApproval(prompt_id="approval-1", approve=False)),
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
                self.assertEqual(self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)).outcome,
                                 client_module.Outcome.NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_prompt_settled_before_the_answer_landed_is_refused(self):
        gateway = FakeGateway([clarify()], respond_status="already_resolved")
        self.assertEqual(self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER)),
                         client_module.ActionResult(client_module.Outcome.REFUSED, answer="already_resolved"))

    # --- failures ------------------------------------------------------------------------

    def test_no_gateway_to_find_fails_before_any_connection(self):
        for error in (ValueError("invalid profile name"), OSError("no socket"), TimeoutError()):
            with self.subTest(error=type(error).__name__):
                gateway = FakeGateway([clarify()])
                gateway.find_raises = error
                result = self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
                self.assertEqual(result.outcome, client_module.Outcome.FAILED)
                self.assertEqual(gateway.connected_to, [])

    def test_a_refused_or_lost_connection_fails_and_says_why_in_a_bounded_word(self):
        # Before the answer went out nothing reached the session; after it, the answer may have landed.
        for method, outcome in (("session.resume", client_module.Outcome.FAILED),
                                ("clarify.respond", client_module.Outcome.UNKNOWN)):
            with self.subTest(method=method):
                gateway = FakeGateway([clarify()])
                gateway.raise_on[method] = FakeRpcError("permission_denied")
                result = self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
                self.assertEqual(result.outcome, outcome)
                self.assertEqual(result.reason, "FakeRpcError: permission_denied")
        gateway = FakeGateway([clarify()])
        gateway.connect_raises = OSError(f"{SESSION_ID} {ANSWER}")
        result = self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual((result.outcome, result.reason), (client_module.Outcome.FAILED, "OSError"))

    def test_a_reason_never_carries_free_text(self):
        gateway = FakeGateway([clarify()])
        gateway.raise_on["session.resume"] = FakeRpcError(f"refused {ANSWER} for {SESSION_ID}")
        result = self.act(gateway, client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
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
                                           client_module.AnswerQuestion(prompt_id="clarify-1", words=ANSWER))
        self.assertEqual(asyncio.run(from_a_loop()).outcome, client_module.Outcome.TAKEN)


class ReadNewPromptTest(unittest.TestCase):
    """The gateway's own copy of a prompt that has just opened, for the listener to text."""

    def read(self, gateway: FakeGateway, kind: str = "clarify", numbered: frozenset = frozenset(),
             delays: tuple[float, ...] = ()):
        return gateway.client(prompt_wait_delays=delays).read_new_prompt(TARGET, kind, numbered)

    def test_a_question_is_read_with_its_id_its_own_words_and_its_choices(self):
        gateway = FakeGateway([approval(), clarify("clarify-3", question="Main or staging?",
                                                   choices=["main", "staging", 7, " "])])
        self.assertEqual(self.read(gateway), client_module.PromptRead((client_module.GatewayPrompt(
            prompt_id="clarify-3", text="Main or staging?", choices=("main", "staging")),)))
        self.assertEqual(gateway.found_for, [PROFILE])
        self.assertEqual(gateway.calls, [("session.resume", {"session_id": SESSION_ID, "omit_messages": True})])

    def test_an_approval_is_read_with_its_own_command_and_no_choices(self):
        gateway = FakeGateway([clarify(), approval("approval-4", command="make deploy-production")])
        self.assertEqual(self.read(gateway, kind="approval").prompts,
                         (client_module.GatewayPrompt(prompt_id="approval-4", text="make deploy-production",
                                                      approvable_by_text=True),))

    def test_a_prompt_the_board_numbered_already_is_passed_over(self):
        gateway = FakeGateway([clarify("clarify-1"), clarify("clarify-2", question="Which file?")])
        (prompt,) = self.read(gateway, numbered=frozenset({"clarify-1"})).prompts
        self.assertEqual((prompt.prompt_id, prompt.text), ("clarify-2", "Which file?"))

    def test_two_new_prompts_of_the_kind_give_none_at_once(self):
        gateway = FakeGateway([clarify("clarify-1"), clarify("clarify-2")])
        self.assertEqual(self.read(gateway, delays=(0, 0)),
                         client_module.PromptRead((), client_module.MORE_THAN_ONE_PROMPT))
        self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_prompt_without_usable_ids_or_words_gives_none(self):
        for broken in ({**clarify(), "prompt_id": ""}, {**clarify(), "execution_generation": "4"},
                       {**clarify(), "question": "  "}, {**clarify(), "question": None},
                       {**approval(), "command": ""}):
            with self.subTest(broken=broken):
                gateway = FakeGateway([broken])
                self.assertEqual(self.read(gateway, kind=broken["kind"]),
                                 client_module.PromptRead((), client_module.UNUSABLE_PROMPT))

    def test_a_read_sends_nothing_but_the_attach(self):
        for prompts in ([clarify()], [], [clarify("a"), clarify("b")]):
            with self.subTest(prompts=len(prompts)):
                gateway = FakeGateway(prompts)
                self.read(gateway, delays=(0,))
                self.assertEqual(set(gateway.methods()), {"session.resume"})

    # --- the gateway records a prompt after the hook the event comes from ---------------

    def test_a_prompt_the_gateway_records_late_is_waited_for_on_one_connection(self):
        gateway = FakeGateway([clarify("clarify-5")])
        gateway.prompts_in_turn = [[], [approval()]]
        (prompt,) = self.read(gateway, delays=(0, 0, 0)).prompts
        self.assertEqual(prompt.prompt_id, "clarify-5")
        self.assertEqual(gateway.methods(), ["session.resume"] * 3)
        self.assertEqual(gateway.connected_to, [ENDPOINT])

    def test_the_wait_is_bounded_and_then_gives_none(self):
        gateway = FakeGateway([approval()])
        self.assertEqual(self.read(gateway, delays=(0, 0, 0)),
                         client_module.PromptRead((), client_module.NO_OPEN_PROMPT))
        self.assertEqual(gateway.methods(), ["session.resume"] * 4)
        self.assertEqual(gateway.connected_to, [ENDPOINT])

    def test_the_listeners_wait_is_eight_attaches_over_ten_seconds(self):
        self.assertEqual(len(client_module.PROMPT_WAIT_DELAYS), 7)
        self.assertAlmostEqual(sum(client_module.PROMPT_WAIT_DELAYS), 10.0)
        self.assertEqual(client_module.DEFAULT_CLIENT._prompt_wait_delays, client_module.PROMPT_WAIT_DELAYS)

    # --- failures ------------------------------------------------------------------------

    def test_a_gateway_not_found_refused_or_lost_gives_none_and_a_bounded_word(self):
        found = FakeGateway([clarify()])
        found.find_raises = OSError(f"{SESSION_ID} no socket")
        refused = FakeGateway([clarify()])
        refused.raise_on["session.resume"] = FakeRpcError("permission_denied")
        lost = FakeGateway([clarify()])
        lost.connect_raises = OSError(f"{SESSION_ID} {ANSWER}")
        for gateway, reason in ((found, "OSError"), (refused, "FakeRpcError: permission_denied"), (lost, "OSError")):
            with self.subTest(reason=reason):
                self.assertEqual(self.read(gateway), client_module.PromptRead((), reason))
        self.assertEqual(found.connected_to, [])
        self.assertEqual(refused.methods(), ["session.resume"])


class ReadBatchQuestionTest(unittest.TestCase):
    """A question the gateway sends a viewer as one batch request, which the attach lists under open_requests."""

    def setUp(self):
        REDACTED_TEXTS.clear()

    def read(self, gateway: FakeGateway, kind: str = "clarify", numbered: frozenset = frozenset(),
             delays: tuple[float, ...] = (), redact=stand_in_redaction):
        return gateway.client(prompt_wait_delays=delays, redact=redact).read_new_prompt(TARGET, kind, numbered)

    def test_the_live_shape_gives_its_question_bound_to_the_request_and_its_qid(self):
        gateway = FakeGateway([], open_requests=[clarify_request()])
        self.assertEqual(self.read(gateway), client_module.PromptRead((client_module.GatewayPrompt(
            prompt_id=BATCH_ID, text="Which branch?", choices=("main", "staging"), question_id="q0"),)))
        self.assertEqual(gateway.calls, [("session.resume", {"session_id": SESSION_ID, "omit_messages": True})])

    def test_a_batch_of_three_gives_three_prompts_in_its_own_order(self):
        gateway = FakeGateway([], open_requests=[clarify_request(
            BATCH_ID, ("Which branch?", ["main", "staging"]), ("Which file?", []), ("Run the tests first?", ["yes", 7, " "]))])
        read = self.read(gateway)
        self.assertEqual([(prompt.prompt_id, prompt.question_id, prompt.text, prompt.choices) for prompt in read.prompts], [
            (BATCH_ID, "q0", "Which branch?", ("main", "staging")),
            (BATCH_ID, "q1", "Which file?", ()),
            (BATCH_ID, "q2", "Run the tests first?", ("yes",))])

    def test_each_question_and_choice_goes_through_the_redaction(self):
        gateway = FakeGateway([], open_requests=[clarify_request(
            BATCH_ID, (f"Use {UNREDACTED} here?", [f"keep {UNREDACTED}", "drop it"]))])
        (prompt,) = self.read(gateway).prompts
        self.assertEqual((prompt.text, prompt.choices), ("Use *** here?", ("keep ***", "drop it")))
        self.assertEqual(REDACTED_TEXTS, [f"Use {UNREDACTED} here?", f"keep {UNREDACTED}", "drop it"])

    def test_a_redaction_that_fails_texts_nothing(self):
        def broken(text: str) -> str:
            raise ImportError("no Hermes here")
        gateway = FakeGateway([], open_requests=[clarify_request()])
        self.assertEqual(self.read(gateway, redact=broken), client_module.PromptRead((), client_module.NOT_REDACTED))

    def test_a_question_the_redaction_empties_is_unusable(self):
        gateway = FakeGateway([], open_requests=[clarify_request(BATCH_ID, (UNREDACTED, []))])
        self.assertEqual(self.read(gateway, redact=lambda text: text.replace(UNREDACTED, " ")),
                         client_module.PromptRead((), client_module.UNUSABLE_PROMPT))

    def test_sudo_secret_and_other_requests_are_never_read(self):
        for method in ("sudo", "secret", "ui.confirm", "Clarify"):
            with self.subTest(method=method):
                REDACTED_TEXTS.clear()
                other = {"id": "srq-aaaaaaaaaaaa", "method": method,
                         "params": {"questions": clarify_request()["params"]["questions"], "prompt": "Password:",
                                    "session_id": SESSION_ID}}
                gateway = FakeGateway([], open_requests=[other])
                self.assertEqual(self.read(gateway, delays=(0,)), client_module.PromptRead((), client_module.NO_OPEN_PROMPT))
                gateway = FakeGateway([clarify("clarify-8")], open_requests=[other])
                self.assertEqual([prompt.prompt_id for prompt in self.read(gateway).prompts], ["clarify-8"])
                self.assertEqual(REDACTED_TEXTS, [])

    def test_an_approval_read_never_looks_at_open_requests(self):
        gateway = FakeGateway([approval("approval-6")], open_requests=[clarify_request()])
        self.assertEqual([prompt.prompt_id for prompt in self.read(gateway, kind="approval").prompts], ["approval-6"])

    def test_a_request_the_board_numbered_already_is_passed_over(self):
        gateway = FakeGateway([clarify("clarify-9")], open_requests=[clarify_request()])
        self.assertEqual([prompt.prompt_id for prompt in self.read(gateway, numbered=frozenset({BATCH_ID})).prompts],
                         ["clarify-9"])

    def test_when_the_event_cannot_be_told_its_own_question_none_is_read(self):
        cases = {"two new requests": ([], [clarify_request(), clarify_request("srq-bbbbbbbbbbbb")]),
                 "a new prompt and a new request": ([clarify()], [clarify_request()])}
        for label, (prompts, requests) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway(prompts, open_requests=requests)
                self.assertEqual(self.read(gateway, delays=(0, 0)),
                                 client_module.PromptRead((), client_module.MORE_THAN_ONE_PROMPT))
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_request_without_usable_ids_or_words_gives_none(self):
        good = clarify_request(BATCH_ID, ("Which branch?", []), ("Which file?", []))
        questions = good["params"]["questions"]
        broken = {
            "no id": {**good, "id": ""}, "an id that is no string": {**good, "id": 7},
            "no params": {**good, "params": None}, "no questions": {**good, "params": {"questions": []}},
            "questions that are no list": {**good, "params": {"questions": "Which branch?"}},
            "a question that is no object": {**good, "params": {"questions": [questions[0], "Which file?"]}},
            "a question with no qid": {**good, "params": {"questions": [questions[0], {**questions[1], "qid": ""}]}},
            "a qid that is no string": {**good, "params": {"questions": [questions[0], {**questions[1], "qid": 1}]}},
            "two questions with one qid": {**good, "params": {"questions": [questions[0], {**questions[1], "qid": "q0"}]}},
            "a question with no words": {**good, "params": {"questions": [questions[0], {**questions[1], "question": " "}]}},
            "a question that is no string": {**good, "params": {"questions": [{**questions[0], "question": None}]}},
        }
        for label, request in broken.items():
            with self.subTest(label):
                gateway = FakeGateway([], open_requests=[request])
                self.assertEqual(self.read(gateway), client_module.PromptRead((), client_module.UNUSABLE_PROMPT))

    def test_an_attach_whose_open_requests_is_no_list_shows_no_request(self):
        gateway = FakeGateway([])
        gateway.answers["session.resume"]["open_requests"] = {BATCH_ID: clarify_request()}
        self.assertEqual(self.read(gateway), client_module.PromptRead((), client_module.NO_OPEN_PROMPT))

    def test_a_request_the_gateway_lists_late_is_waited_for_on_one_connection(self):
        gateway = FakeGateway([], open_requests=[clarify_request()])
        gateway.requests_in_turn = [[], [clarify_request(method="sudo")]]
        (prompt,) = self.read(gateway, delays=(0, 0, 0)).prompts
        self.assertEqual((prompt.prompt_id, prompt.question_id), (BATCH_ID, "q0"))
        self.assertEqual((gateway.methods(), gateway.connected_to), (["session.resume"] * 3, [ENDPOINT]))


class LockAnswerTest(unittest.TestCase):
    """A batch question is answered with clarify.lock, on the recorded request id and qid alone."""

    def act(self, gateway: FakeGateway, request_id: str = BATCH_ID, question_id: str = "q0"):
        return gateway.client().act(TARGET, client_module.LockAnswer(request_id=request_id, question_id=question_id,
                                                                     words=ANSWER))

    def test_the_answer_attaches_then_locks_the_recorded_question_and_nothing_else(self):
        gateway = FakeGateway([clarify()], open_requests=[clarify_request(BATCH_ID, ("Which branch?", []), ("Which file?", []))])
        gateway.answers["clarify.lock"] = {"status": "ok", "remaining": ["q0"]}
        self.assertEqual(self.act(gateway, question_id="q1"),
                         client_module.ActionResult(client_module.Outcome.TAKEN, answer="ok", remaining=("q0",)))
        self.assertEqual(gateway.calls, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("clarify.lock", {"request_id": BATCH_ID, "question_id": "q1", "answer": ANSWER}),
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),  # the fresh look at what was saved
        ])

    def test_an_expired_lock_is_refused(self):
        gateway = FakeGateway([], open_requests=[clarify_request()])
        gateway.answers["clarify.lock"] = {"status": "expired"}
        self.assertEqual(self.act(gateway).outcome, client_module.Outcome.REFUSED)
        self.assertEqual(gateway.methods(), ["session.resume", "clarify.lock"])

    def test_with_the_recorded_request_or_question_no_longer_listed_nothing_is_locked(self):
        cases = {
            "no request": [], "another request": [clarify_request("srq-bbbbbbbbbbbb")],
            "its id under sudo": [clarify_request(method="sudo")],
            "its id under secret": [clarify_request(method="secret")],
            "its id twice": [clarify_request(), clarify_request()],
            "no such qid": [{**clarify_request(), "params": {"questions": [
                {"qid": "q7", "question": "Which?", "choices": []}]}}],
            "an unusable request": [{**clarify_request(), "params": {"questions": []}}],
        }
        for label, requests in cases.items():
            with self.subTest(label):
                gateway = FakeGateway([clarify()], open_requests=requests)
                self.assertEqual(self.act(gateway).outcome, client_module.Outcome.NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_batch_question_is_never_answered_through_the_prompts(self):
        gateway = FakeGateway([clarify(BATCH_ID)], open_requests=[])
        self.assertEqual(self.act(gateway).outcome, client_module.Outcome.NOT_OPEN)
        self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_lock_refused_with_an_error_leaves_the_state_unknown_with_its_bounded_word(self):
        gateway = FakeGateway([], open_requests=[clarify_request()])
        gateway.raise_on["clarify.lock"] = FakeRpcError("invalid_params")
        self.assertEqual(self.act(gateway), client_module.ActionResult(client_module.Outcome.UNKNOWN,
                                                                       "FakeRpcError: invalid_params"))


class ClosedMethodListTest(unittest.TestCase):
    def test_the_closed_list_is_attach_answer_lock_approve_and_interrupt(self):
        self.assertEqual(client_module.ALLOWED_METHODS,
                         frozenset({"session.resume", "clarify.respond", "clarify.lock", "approval.respond",
                                    "session.interrupt"}))
        self.assertEqual(client_module.APPROVAL_CHOICES, frozenset({"once", "deny"}))

    def test_any_other_method_is_refused_before_it_is_sent(self):
        gateway = FakeGateway()
        for method in (*FORBIDDEN_METHODS, "session.active_list", "session.transcript", "session.detach",
                       "request.answer", "clarify.LOCK", ""):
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

    def test_no_server_request_is_ever_answered_with_a_frame_of_its_own(self):
        # Every request leaves through `send`, as an RPC on the closed list; nothing writes a raw
        # frame, and nothing names the verb that answers a server request a client never saw.
        source = (Path(PLUGIN_DIRECTORY) / "gateway_session_client.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("client.rpc("), 1)
        for written in ("websocket", ".send(", "srq-", "\"result\""):
            with self.subTest(written=written):
                self.assertNotIn(written, source)
        for path in sorted(Path(PLUGIN_DIRECTORY).glob("*.py")):
            with self.subTest(file=path.name):
                self.assertNotIn("request.answer", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
