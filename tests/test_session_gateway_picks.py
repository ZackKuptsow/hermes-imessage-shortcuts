"""A pick: the K-th choice of a question, taken from the fresh attach and never from the text.

These run under any Python, with discovery and the client stood in for (`FakeGateway`).
A pick carries only ids and two numbers. The client takes the K-th choice string from the same
attach that checks the question is still open, exactly as the gateway holds it, and sends that
with `clarify.lock` (a batch question) or `clarify.respond` (a pending one): what Hermes's own
clients send when a person picks a choice (docs/session-commands.md, "Picking a choice").
"""

from __future__ import annotations

import dataclasses
import json
import unittest

from support import plugin_module
from test_session_gateway_client import (
    BATCH_ID,
    GENERATION,
    SESSION_ID,
    TARGET,
    UNREDACTED,
    FakeGateway,
    clarify,
    clarify_request,
)

client_module = plugin_module("gateway_session_client")

TAKEN = client_module.Outcome.TAKEN
NOT_OPEN = client_module.Outcome.NOT_OPEN
OFFERED = ["main (Recommended)", "staging"]


def multi(question: dict) -> dict:
    return {**question, "multi_select": True}


class PickPendingChoiceTest(unittest.TestCase):
    """A question the gateway holds as a pending control: `clarify.respond` with the choice's own string."""

    def pick(self, gateway: FakeGateway, choice: int, count: int = 2, prompt_id: str = "clarify-1"):
        return gateway.client().act(TARGET, client_module.PickChoice(prompt_id=prompt_id, choice=choice,
                                                                     choice_count=count))

    def test_a_pick_sends_the_snapshots_kth_choice_string_with_clarify_respond(self):
        for choice, sent in ((1, "main (Recommended)"), (2, "staging")):
            with self.subTest(choice=choice):
                gateway = FakeGateway([clarify(choices=OFFERED)])
                self.assertEqual(self.pick(gateway, choice).outcome, TAKEN)
                self.assertEqual(gateway.calls, [
                    ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
                    ("clarify.respond", {"session_id": SESSION_ID, "execution_generation": GENERATION,
                                         "prompt_id": "clarify-1", "answer": sent})])

    def test_a_multi_select_pick_sends_the_one_choice_as_a_json_array(self):
        gateway = FakeGateway([multi(clarify(choices=["lint", "tests", "café"]))])
        self.assertEqual(self.pick(gateway, 3, count=3).outcome, TAKEN)
        self.assertEqual(gateway.calls[-1][1]["answer"], '["café"]')

    def test_a_pick_out_of_range_or_after_the_choices_changed_sends_nothing(self):
        cases = {"choice 3 of 2": ([clarify(choices=OFFERED)], 3, 2),
                 "choice 0": ([clarify(choices=OFFERED)], 0, 2),
                 "a choice more than texted": ([clarify(choices=[*OFFERED, "release"])], 1, 2),
                 "a choice fewer than texted": ([clarify(choices=["main"])], 1, 2),
                 "no choices now": ([clarify(choices=[])], 1, 2),
                 "a blank choice": ([clarify(choices=["main", " "])], 1, 2),
                 "a choice that is no string": ([clarify(choices=["main", 7])], 1, 2),
                 "choices that are no list": ([clarify(choices="main")], 1, 1),
                 "the question closed": ([clarify("clarify-2", choices=OFFERED)], 1, 2)}
        for label, (prompts, choice, count) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway(prompts)
                self.assertEqual(self.pick(gateway, choice, count).outcome, NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_a_pick_the_gateway_settled_first_is_refused(self):
        gateway = FakeGateway([clarify(choices=OFFERED)], respond_status="already_resolved")
        self.assertEqual(self.pick(gateway, 1).outcome, client_module.Outcome.REFUSED)


class PickBatchChoiceTest(unittest.TestCase):
    """A question of a batch request: `clarify.lock` on its request and qid with the choice's own string."""

    def pick(self, gateway: FakeGateway, choice: int, count: int = 2, question_id: str = "q0"):
        return gateway.client().act(TARGET, client_module.LockChoice(request_id=BATCH_ID, question_id=question_id,
                                                                     choice=choice, choice_count=count))

    def test_a_pick_locks_the_snapshots_kth_choice_string_on_the_recorded_request_and_qid(self):
        gateway = FakeGateway([], open_requests=[clarify_request(BATCH_ID, ("Which file?", []),
                                                                 ("Which branch?", OFFERED))])
        self.assertEqual(self.pick(gateway, 2, question_id="q1").outcome, TAKEN)
        self.assertEqual(gateway.calls, [
            ("session.resume", {"session_id": SESSION_ID, "omit_messages": True}),
            ("clarify.lock", {"request_id": BATCH_ID, "question_id": "q1", "answer": "staging"})])

    def test_the_pick_is_the_gateways_own_string_never_the_redacted_copy_that_was_texted(self):
        raw = f"keep {UNREDACTED}"
        gateway = FakeGateway([], open_requests=[clarify_request(BATCH_ID, ("Which?", [raw, "drop it"]))])
        (texted,) = gateway.client().read_new_prompt(TARGET, client_module.HERMES_QUESTION_KIND, frozenset()).prompts
        self.assertEqual(texted.choices, ("keep ***", "drop it"))
        self.assertEqual(self.pick(gateway, 1).outcome, TAKEN)
        self.assertEqual(gateway.calls[-1], ("clarify.lock", {"request_id": BATCH_ID, "question_id": "q0",
                                                              "answer": raw}))

    def test_a_multi_select_pick_locks_the_one_choice_as_a_json_array(self):
        request = clarify_request(BATCH_ID, ("Which checks?", ["lint", "tests"]))
        request["params"]["questions"][0]["multi_select"] = True
        gateway = FakeGateway([], open_requests=[request])
        self.assertEqual(self.pick(gateway, 2).outcome, TAKEN)
        self.assertEqual(json.loads(gateway.calls[-1][1]["answer"]), ["tests"])

    def test_a_pick_out_of_range_or_after_the_choices_changed_locks_nothing(self):
        cases = {"choice 3 of 2": ([clarify_request(BATCH_ID, ("Which?", OFFERED))], 3, 2),
                 "choice 0": ([clarify_request(BATCH_ID, ("Which?", OFFERED))], 0, 2),
                 "a choice more than texted": ([clarify_request(BATCH_ID, ("Which?", [*OFFERED, "x"]))], 2, 2),
                 "no choices now": ([clarify_request(BATCH_ID, ("Which?", []))], 1, 2),
                 "a blank choice": ([clarify_request(BATCH_ID, ("Which?", ["main", ""]))], 1, 2),
                 "the request withdrawn": ([], 1, 2),
                 "another request": ([clarify_request("srq-bbbbbbbbbbbb", ("Which?", OFFERED))], 1, 2),
                 "its id under sudo": ([clarify_request(BATCH_ID, ("Which?", OFFERED), method="sudo")], 1, 2)}
        for label, (requests, choice, count) in cases.items():
            with self.subTest(label):
                gateway = FakeGateway([clarify(BATCH_ID, choices=OFFERED)], open_requests=requests)
                self.assertEqual(self.pick(gateway, choice, count).outcome, NOT_OPEN)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_an_expired_lock_is_refused(self):
        gateway = FakeGateway([], open_requests=[clarify_request()])
        gateway.answers["clarify.lock"] = {"status": "expired"}
        self.assertEqual(self.pick(gateway, 1).outcome, client_module.Outcome.REFUSED)


class ReadMultiSelectTest(unittest.TestCase):
    """The read keeps whether a question takes several choices, so its text can say a text picks one."""

    def read(self, gateway: FakeGateway):
        return gateway.client().read_new_prompt(TARGET, client_module.HERMES_QUESTION_KIND, frozenset())

    def test_a_pending_question_is_read_with_its_multi_select(self):
        for question, expected in ((multi(clarify(choices=OFFERED)), True), (clarify(choices=OFFERED), False),
                                   ({**clarify(choices=OFFERED), "multi_select": "yes"}, False)):
            with self.subTest(expected=expected):
                (prompt,) = self.read(FakeGateway([question])).prompts
                self.assertIs(prompt.multi_select, expected)

    def test_a_batch_question_is_read_with_its_multi_select(self):
        request = clarify_request(BATCH_ID, ("Which checks?", ["lint", "tests"]), ("Which branch?", OFFERED))
        request["params"]["questions"][0]["multi_select"] = True
        prompts = self.read(FakeGateway([], open_requests=[request])).prompts
        self.assertEqual([prompt.multi_select for prompt in prompts], [True, False])


class PickCarriesNoWordsTest(unittest.TestCase):
    def test_a_pick_carries_ids_and_numbers_and_no_string_from_a_text(self):
        for action, fields in ((client_module.PickChoice, {"prompt_id": str, "choice": int, "choice_count": int}),
                               (client_module.LockChoice, {"request_id": str, "question_id": str, "choice": int,
                                                           "choice_count": int})):
            with self.subTest(action=action.__name__):
                self.assertEqual({field.name: field.type for field in dataclasses.fields(action)},
                                 {name: kind.__name__ for name, kind in fields.items()})


if __name__ == "__main__":
    unittest.main()
