"""An approval a text may answer: approve once only what Hermes would let a person approve beyond one run.

Hermes's approval mode on Zack's Mac is `smart`: a guardian model answers APPROVE, DENY or
ESCALATE for a flagged command. On ESCALATE a person is asked as under manual approvals; on
DENY, with a person present, the person is asked for a one-time override. The gateway records
either as a pending approval, and the attach shows them alike but for its `choices`: once and
deny, plus session and always only when the guard did not refuse it and Hermes allows a wider
grant (`gateway/session_pending_controls.py`, `register`). Zack's ruling of 2026-12-08: a text
may approve only a command the guardian was unsure about; one it refused is texted as refused,
may be denied by text, and approved only at the Mac. The one signal the attach gives is
`session` among the prompt's `choices`, so only such a prompt may be approved by text, and a
missing or unexpected `choices` may not.

These run under any Python: the gateway client is stood in for (`FakeGateway`, a recording
act), and the board is real.
"""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from session_stand_ins import FAST, PROMPT_GONE
from support import plugin_module
from test_session_gateway_client import GENERATION, SESSION_ID, TARGET, FakeGateway, approval, clarify

client_module = plugin_module("gateway_session_client")
session_board = plugin_module("session_board")
session_control = plugin_module("session_control")
session_reports = plugin_module("session_reports")
session_text = plugin_module("session_text")

APPROVAL = session_board.PromptKind.APPROVAL
AT_THE_MAC = client_module.Outcome.AT_THE_MAC
TAKEN = client_module.Outcome.TAKEN
ESCALATED = ["once", "deny", "session", "always"]  # the guard was unsure: a person is asked as under manual
ESCALATED_NOT_ALWAYS = ["once", "deny", "session"]  # allow_permanent false for another reason
ONE_RUN_ONLY = ["once", "deny"]  # the guard refused it (smart_denied), or another one-run-only prompt


def approval_with(choices: object, prompt_id: str = "approval-1", **extra: object) -> dict:
    """An approval as the attach lists it, with *choices* as given (a missing key when *choices* is ...)."""
    prompt = {**approval(prompt_id), **extra}
    if choices is ...:
        del prompt["choices"]
    else:
        prompt["choices"] = choices
    return prompt


class ReadTest(unittest.TestCase):
    """The read on `prompt_opened` records whether the approval may be approved by text."""

    def read(self, gateway: FakeGateway, kind: str = "approval"):
        return gateway.client().read_new_prompt(TARGET, kind, frozenset())

    def test_an_approval_whose_choices_include_session_may_be_approved_by_text(self):
        for choices in (ESCALATED, ESCALATED_NOT_ALWAYS, ["deny", "session", "once"]):
            with self.subTest(choices=choices):
                (prompt,) = self.read(FakeGateway([approval_with(choices)])).prompts
                self.assertEqual(prompt, client_module.GatewayPrompt(prompt_id="approval-1", text="make test",
                                                                     approvable_by_text=True))

    def test_an_approval_offered_only_once_or_deny_may_not_be_approved_by_text(self):
        (prompt,) = self.read(FakeGateway([approval_with(ONE_RUN_ONLY)])).prompts
        self.assertEqual(prompt, client_module.GatewayPrompt(prompt_id="approval-1", text="make test"))
        self.assertIs(prompt.approvable_by_text, False)

    def test_an_edit_prompt_may_not_be_approved_by_text_whatever_it_lists(self):
        # Hermes cuts an edit prompt to once/deny (`register`); one that listed more is still refused.
        for choices in (ONE_RUN_ONLY, ESCALATED):
            with self.subTest(choices=choices):
                (prompt,) = self.read(FakeGateway([approval_with(choices, edit={"path": "x"})])).prompts
                self.assertIs(prompt.approvable_by_text, False)

    def test_missing_or_malformed_choices_may_not_be_approved_by_text(self):
        cases = {"missing": ..., "none": None, "a string": "once deny session", "a set": {"once", "session"},
                 "a dict": {"session": True}, "empty": [], "an unknown choice": ["once", "deny", "session", "forever"],
                 "a non-string": ["once", "deny", "session", 1], "no once": ["deny", "session"],
                 "session in other case": ["once", "deny", "Session"], "nested": [["once", "session"]]}
        for name, choices in cases.items():
            with self.subTest(name):
                (prompt,) = self.read(FakeGateway([approval_with(choices)])).prompts
                self.assertIs(prompt.approvable_by_text, False)

    def test_a_question_is_never_marked_approvable(self):
        (prompt,) = self.read(FakeGateway([clarify(choices=["session", "once"])]), kind="clarify").prompts
        self.assertIs(prompt.approvable_by_text, False)


class ApproveAtAnswerTimeTest(unittest.TestCase):
    """The same fresh attach that finds the approval open must still list `session`, or nothing is sent."""

    def act(self, gateway: FakeGateway, approve: bool):
        return gateway.client().act(TARGET, client_module.AnswerApproval(prompt_id="approval-1", approve=approve))

    def test_yes_on_an_approval_offered_only_once_or_deny_sends_nothing_past_the_attach(self):
        gateway = FakeGateway([approval_with(ONE_RUN_ONLY)])
        self.assertEqual(self.act(gateway, approve=True), client_module.ActionResult(AT_THE_MAC))
        self.assertEqual(gateway.methods(), ["session.resume"])

    def test_yes_on_an_approval_that_lost_session_since_its_text_sends_nothing(self):
        for choices in (ONE_RUN_ONLY, ..., None, ["once", "deny", "session", "forever"]):
            with self.subTest(choices=choices):
                gateway = FakeGateway([approval_with(choices)])
                self.assertEqual(self.act(gateway, approve=True).outcome, AT_THE_MAC)
                self.assertEqual(gateway.methods(), ["session.resume"])

    def test_no_still_denies_an_approval_offered_only_once_or_deny(self):
        for choices in (ONE_RUN_ONLY, ..., "garbage"):
            with self.subTest(choices=choices):
                gateway = FakeGateway([approval_with(choices)])
                self.assertEqual(self.act(gateway, approve=False).outcome, TAKEN)
                self.assertEqual(gateway.calls[-1], ("approval.respond", {
                    "session_id": SESSION_ID, "execution_generation": GENERATION, "prompt_id": "approval-1",
                    "choice": "deny"}))

    def test_yes_on_an_approval_that_lists_session_approves_once_and_never_wider(self):
        for choices in (ESCALATED, ESCALATED_NOT_ALWAYS):
            with self.subTest(choices=choices):
                gateway = FakeGateway([approval_with(choices)])
                self.assertEqual(self.act(gateway, approve=True).outcome, TAKEN)
                self.assertEqual(gateway.methods(), ["session.resume", "approval.respond"])
                self.assertEqual(gateway.calls[-1][1]["choice"], "once")


def board_with_approval(approvable_by_text: bool):
    """A board holding session 1 (dotfiles) and its approval 1, recorded as the read found it."""
    board = session_board.SessionBoard()
    board.switch_on("local-one", "default", "dotfiles")
    copy = client_module.GatewayPrompt(prompt_id="approval-1", text="make test", approvable_by_text=approvable_by_text)
    board.open_prompts("local-one", "request-a", APPROVAL, (copy,))
    return board


class RecordingAct:
    """Stands in for the gateway client's act: records each action, answers with *result*."""

    def __init__(self, result=client_module.ActionResult(TAKEN)):
        self.actions: list[object] = []
        self.result = result

    def __call__(self, target, action):
        self.actions.append(action)
        return self.result


class BoardTest(unittest.TestCase):
    def test_the_board_records_with_its_number_whether_an_approval_may_be_approved_by_text(self):
        for approvable in (True, False):
            with self.subTest(approvable=approvable):
                self.assertIs(board_with_approval(approvable).prompt(1).approvable_by_text, approvable)

    def test_a_prompt_opened_without_saying_is_not_approvable(self):
        board = session_board.SessionBoard()
        board.switch_on("local-one", "default", "dotfiles")
        opened = board.open_prompt("local-one", "request-a", APPROVAL, "make test", prompt_id="approval-1")
        unsaid = SimpleNamespace(prompt_id="approval-2", text="make lint", choices=(), question_id="",
                                 multi_select=False)
        (copied,) = board.open_prompts("local-one", "request-b", APPROVAL, (unsaid,))
        self.assertEqual((opened.approvable_by_text, copied.approvable_by_text), (False, False))
        self.assertIs(board.open_prompt("local-one", "request-c", APPROVAL, "make", prompt_id="approval-3",
                                        approvable_by_text=True).approvable_by_text, True)


class ReplyTest(unittest.TestCase):
    def answer(self, board, text: str, act: RecordingAct):
        # The look after an action finds the prompt gone: the session agrees whatever Hermes took.
        calls = session_control.session_confirm.SessionCalls(act=act, look=lambda target: PROMPT_GONE)
        return asyncio.run(session_control.answer_session_text(text, board, calls, session_reports.PromptReports(),
                                                               timing=FAST))

    def test_yes_on_an_approval_recorded_as_not_approvable_sends_nothing_not_even_an_attach(self):
        act = RecordingAct()
        for text in ("/s 1 yes", "/S 1 YES!", "/s 1 yes."):
            with self.subTest(text=text):
                reply = self.answer(board_with_approval(False), text, act)
                self.assertEqual((reply.text, reply.outcome), (session_text.APPROVE_AT_THE_MAC_TEXT, "at_the_mac"))
        self.assertEqual(act.actions, [])

    def test_no_on_an_approval_recorded_as_not_approvable_still_denies_it(self):
        act = RecordingAct()
        reply = self.answer(board_with_approval(False), "/s 1 no", act)
        self.assertEqual(act.actions, [client_module.AnswerApproval(prompt_id="approval-1", approve=False)])
        self.assertEqual(reply.text, session_text.DENIED_TEXT)

    def test_yes_on_an_approvable_approval_asks_the_client_to_approve_it_once(self):
        act = RecordingAct()
        reply = self.answer(board_with_approval(True), "/s 1 yes", act)
        self.assertEqual(act.actions, [client_module.AnswerApproval(prompt_id="approval-1", approve=True)])
        self.assertEqual(reply.text, session_text.APPROVED_TEXT)

    def test_an_approval_that_lost_session_by_answer_time_gets_the_same_line(self):
        act = RecordingAct(client_module.ActionResult(AT_THE_MAC))
        reply = self.answer(board_with_approval(True), "/s 1 yes", act)
        self.assertEqual(len(act.actions), 1)
        self.assertEqual((reply.text, reply.outcome), (session_text.APPROVE_AT_THE_MAC_TEXT, "at_the_mac"))


class TextTest(unittest.TestCase):
    def test_an_approval_not_approvable_by_text_says_so_and_offers_only_no(self):
        board = board_with_approval(False)
        for answers in (session_board.AnswerMode.CHOICES, session_board.AnswerMode.WORDS):
            with self.subTest(answers=answers):
                self.assertEqual(session_text.compose_prompts_text((board.prompt(1),), "dotfiles", answers),
                                 "Approval 1 from dotfiles:\nmake test\n\n"
                                 "Hermes allows this one only as a single run, as it does for a command its guard "
                                 "refused. To run it, approve it at the Mac.\nTo deny it: /s 1 no")

    def test_an_approvable_approval_reads_as_it_always_has(self):
        board = board_with_approval(True)
        self.assertEqual(session_text.compose_prompts_text((board.prompt(1),), "dotfiles",
                                                           session_board.AnswerMode.CHOICES),
                         "Approval 1 from dotfiles:\nmake test\n\nTo run it once: /s 1 yes\nTo deny it: /s 1 no")

    def test_the_list_marks_an_approval_only_the_mac_can_approve(self):
        board = board_with_approval(False)
        board.open_prompts("local-one", "request-b", APPROVAL, (client_module.GatewayPrompt(
            prompt_id="approval-2", text="make lint", approvable_by_text=True),))
        listed = [(session, board.prompts_of(session.session_id)) for session in board.sessions()]
        self.assertEqual(session_text.compose_session_list(listed),
                         "Session 1, dotfiles (choices only): approval 1 (at the Mac), approval 2")

    def test_the_fixed_line_is_plain_and_names_the_mac(self):
        self.assertEqual(session_text.APPROVE_AT_THE_MAC_TEXT,
                         "That command can be approved only at the Mac, so nothing was sent.")


if __name__ == "__main__":
    unittest.main()
