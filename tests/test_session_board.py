"""The board: switched-on sessions and their open prompts, changed only by the event route.

No text reaches these methods except through the event route's four events; a session
command only reads the board.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from support import plugin_module

session_board = plugin_module("session_board")

APPROVAL = session_board.PromptKind.APPROVAL
QUESTION = session_board.PromptKind.QUESTION


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.board = session_board.SessionBoard()

    def switch_on(self, session_id: str = "local-one", label: str = "dotfiles"):
        return self.board.switch_on(session_id, "default", label)

    # --- sessions ------------------------------------------------------------------------

    def test_a_switched_on_session_is_listed_under_a_number(self):
        first = self.switch_on("local-one", "dotfiles")
        second = self.switch_on("local-two", "notes")
        self.assertEqual((first.number, second.number), (1, 2))
        self.assertEqual(self.board.sessions(), (first, second))
        self.assertEqual(self.board.session(2), second)
        self.assertEqual((second.session_id, second.profile, second.label), ("local-two", "default", "notes"))

    def test_switching_on_again_keeps_the_number_and_takes_the_new_label(self):
        first = self.switch_on("local-one", "dotfiles")
        again = self.switch_on("local-one", "dotfiles-2")
        self.assertEqual(again.number, first.number)
        self.assertEqual(self.board.sessions(), (again,))

    def test_a_session_switched_on_with_no_mode_takes_choices_only(self):
        self.assertIs(self.switch_on().answers, session_board.AnswerMode.CHOICES)

    def test_switching_on_again_takes_the_new_mode_and_keeps_the_number_and_the_open_prompts(self):
        first = self.board.switch_on("local-one", "default", "dotfiles", session_board.AnswerMode.WORDS)
        prompt = self.board.open_prompt("local-one", "request-a", QUESTION, "Which?", prompt_id="clarify-1")
        narrowed = self.board.switch_on("local-one", "default", "dotfiles", session_board.AnswerMode.CHOICES)
        self.assertEqual((first.answers, narrowed.answers),
                         (session_board.AnswerMode.WORDS, session_board.AnswerMode.CHOICES))
        self.assertEqual(narrowed.number, first.number)
        self.assertEqual(self.board.session_for("local-one"), narrowed)
        self.assertEqual(self.board.prompts_of("local-one"), (prompt,))
        widened = self.board.switch_on("local-one", "default", "dotfiles", session_board.AnswerMode.WORDS)
        self.assertEqual((widened.number, widened.answers), (first.number, session_board.AnswerMode.WORDS))

    def test_session_numbers_are_not_reused_after_a_session_is_switched_off(self):
        self.switch_on("local-one")
        self.board.switch_off("local-one")
        self.assertEqual(self.switch_on("local-two").number, 2)
        self.assertIsNone(self.board.session(1))

    def test_switching_off_a_session_that_is_not_on_is_refused(self):
        with self.assertRaises(session_board.SessionNotOnError):
            self.board.switch_off("local-one")

    def test_the_board_holds_at_most_its_cap_of_sessions(self):
        for index in range(session_board.MAXIMUM_SESSIONS):
            self.switch_on(f"local-{index}")
        with self.assertRaises(session_board.BoardFullError):
            self.switch_on("local-one-too-many")
        self.assertEqual(len(self.board.sessions()), session_board.MAXIMUM_SESSIONS)
        self.switch_on("local-0", "relabelled")  # one already on is not a new one
        self.assertEqual(session_board.MAXIMUM_SESSIONS, 8)

    # --- prompts -------------------------------------------------------------------------

    def test_a_prompt_opens_under_a_number_for_a_switched_on_session(self):
        self.switch_on("local-one")
        prompt = self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?", prompt_id="request-a")
        self.assertEqual(prompt.number, 1)
        self.assertEqual(self.board.prompt(1), prompt)
        self.assertEqual((prompt.session_id, prompt.request_id, prompt.kind, prompt.text),
                         ("local-one", "request-a", QUESTION, "Which branch?"))
        self.assertEqual(self.board.prompts_of("local-one"), (prompt,))

    def test_a_prompt_for_a_session_that_is_not_on_is_refused(self):
        with self.assertRaises(session_board.SessionNotOnError):
            self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?", prompt_id="request-a")
        self.assertIsNone(self.board.prompt(1))

    def test_the_same_prompt_posted_twice_is_refused_the_second_time(self):
        self.switch_on("local-one")
        self.board.open_prompt("local-one", "request-a", APPROVAL, "rm -rf build", prompt_id="request-a")
        with self.assertRaises(session_board.DuplicatePromptError):
            self.board.open_prompt("local-one", "request-a", APPROVAL, "rm -rf build", prompt_id="request-a")
        self.assertEqual(len(self.board.prompts_of("local-one")), 1)

    def test_closing_a_prompt_takes_it_off_and_its_number_is_never_reused(self):
        self.switch_on("local-one")
        self.board.open_prompt("local-one", "request-a", APPROVAL, "rm -rf build", prompt_id="request-a")
        self.board.close_prompt("local-one", "request-a")
        self.assertIsNone(self.board.prompt(1))
        self.assertEqual(self.board.open_prompt("local-one", "request-a", APPROVAL, "rm -rf build", prompt_id="request-a").number, 2)

    def test_closing_a_prompt_of_a_session_that_is_not_on_is_refused(self):
        with self.assertRaises(session_board.SessionNotOnError):
            self.board.close_prompt("local-one", "request-a")

    def test_closing_a_prompt_that_is_not_open_changes_nothing(self):
        self.switch_on("local-one")
        kept = self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?", prompt_id="request-a")
        self.board.close_prompt("local-one", "request-unknown")
        self.assertEqual(self.board.prompts_of("local-one"), (kept,))

    def test_a_session_switched_off_takes_its_prompts_with_it(self):
        self.switch_on("local-one")
        self.switch_on("local-two")
        self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?", prompt_id="request-a")
        kept = self.board.open_prompt("local-two", "request-b", QUESTION, "Which file?", prompt_id="request-b")
        self.board.switch_off("local-one")
        self.assertIsNone(self.board.prompt(1))
        self.assertEqual(self.board.prompt(2), kept)
        self.switch_on("local-one")
        self.assertEqual(self.board.prompts_of("local-one"), ())

    def test_forgetting_a_prompt_takes_it_off_by_number(self):
        self.switch_on("local-one")
        self.board.open_prompt("local-one", "request-a", QUESTION, "Which branch?", prompt_id="request-a")
        self.board.forget_prompt(1)
        self.assertIsNone(self.board.prompt(1))
        self.board.forget_prompt(1)  # already gone: nothing to do

    def test_the_board_holds_at_most_its_cap_of_open_prompts(self):
        self.switch_on("local-one")
        for index in range(session_board.MAXIMUM_OPEN_PROMPTS):
            self.board.open_prompt("local-one", f"request-{index}", QUESTION, "Which branch?", prompt_id=f"request-{index}")
        with self.assertRaises(session_board.BoardFullError):
            self.board.open_prompt("local-one", "request-too-many", QUESTION, "Which branch?", prompt_id="request-too-many")
        self.assertEqual(len(self.board.prompts_of("local-one")), session_board.MAXIMUM_OPEN_PROMPTS)
        self.assertEqual(session_board.MAXIMUM_OPEN_PROMPTS, 16)

    def test_prompts_are_listed_by_number_across_sessions(self):
        self.switch_on("local-one")
        self.switch_on("local-two")
        first = self.board.open_prompt("local-two", "request-a", QUESTION, "Which file?", prompt_id="request-a")
        second = self.board.open_prompt("local-one", "request-b", APPROVAL, "make test", prompt_id="request-b")
        third = self.board.open_prompt("local-two", "request-c", APPROVAL, "make lint", prompt_id="request-c")
        self.assertEqual(self.board.prompts_of("local-two"), (first, third))
        self.assertEqual(self.board.prompts_of("local-one"), (second,))

    def test_a_prompt_holds_the_gateways_id_and_choices_and_the_ids_are_listed_per_session(self):
        self.switch_on("local-one")
        self.switch_on("local-two")
        prompt = self.board.open_prompt("local-one", "request-a", QUESTION, "Which?", prompt_id="clarify-9",
                                        choices=("main", "staging"))
        self.board.open_prompt("local-two", "request-b", APPROVAL, "make test", prompt_id="approval-3")
        self.assertEqual((prompt.prompt_id, prompt.choices), ("clarify-9", ("main", "staging")))
        self.assertEqual(self.board.numbered_prompt_ids("local-one"), frozenset({"clarify-9"}))
        self.assertEqual(self.board.numbered_prompt_ids("local-three"), frozenset())

    def test_the_gateways_prompt_numbered_once_is_refused_under_another_request_id(self):
        self.switch_on("local-one")
        self.board.open_prompt("local-one", "request-a", APPROVAL, "make test", prompt_id="approval-1")
        with self.assertRaises(session_board.DuplicatePromptError):
            self.board.open_prompt("local-one", "request-b", APPROVAL, "make test", prompt_id="approval-1")
        self.assertEqual(len(self.board.prompts_of("local-one")), 1)

    def test_the_check_before_the_gateway_is_read_refuses_what_opening_would_and_changes_nothing(self):
        with self.assertRaises(session_board.SessionNotOnError):
            self.board.check_can_open("local-one", "request-a")
        session = self.switch_on("local-one")
        self.assertEqual(self.board.check_can_open("local-one", "request-a"), session)
        self.board.open_prompt("local-one", "request-a", QUESTION, "Which?", prompt_id="clarify-1")
        with self.assertRaises(session_board.DuplicatePromptError):
            self.board.check_can_open("local-one", "request-a")
        for index in range(1, session_board.MAXIMUM_OPEN_PROMPTS):
            self.board.open_prompt("local-one", f"request-{index}", QUESTION, "Which?", prompt_id=f"clarify-{index + 1}")
        with self.assertRaises(session_board.BoardFullError):
            self.board.check_can_open("local-one", "request-too-many")
        self.assertEqual(len(self.board.prompts_of("local-one")), session_board.MAXIMUM_OPEN_PROMPTS)

    def test_the_kinds_are_the_two_the_event_route_takes(self):
        self.assertEqual({kind.value for kind in session_board.PromptKind}, {"approval", "question"})

    # --- a batch: several questions opened by one event --------------------------------------

    def batch(self, count: int, request_id: str = "srq-0123456789ab") -> list[SimpleNamespace]:
        return [SimpleNamespace(prompt_id=request_id, text=f"Question {index}?", choices=("a", "b") if index else (),
                                question_id=f"q{index}", multi_select=index == 2) for index in range(count)]

    def test_a_question_keeps_whether_it_takes_several_choices(self):
        self.switch_on("local-one")
        opened = self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(3))
        self.assertEqual([prompt.multi_select for prompt in opened], [False, False, True])
        alone = self.board.open_prompt("local-one", "request-b", QUESTION, "Which?", prompt_id="clarify-1")
        self.assertIs(alone.multi_select, False)

    def test_a_batch_opens_one_number_per_question_bound_to_its_request_and_qid(self):
        self.switch_on("local-one")
        opened = self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(3))
        self.assertEqual([(prompt.number, prompt.prompt_id, prompt.question_id, prompt.text, prompt.choices)
                          for prompt in opened], [
            (1, "srq-0123456789ab", "q0", "Question 0?", ()),
            (2, "srq-0123456789ab", "q1", "Question 1?", ("a", "b")),
            (3, "srq-0123456789ab", "q2", "Question 2?", ("a", "b"))])
        self.assertEqual({prompt.request_id for prompt in opened}, {"request-a"})
        self.assertEqual(self.board.prompts_of("local-one"), opened)
        self.assertEqual(self.board.numbered_prompt_ids("local-one"), frozenset({"srq-0123456789ab"}))

    def test_one_close_takes_every_question_of_the_batch_and_no_number_is_reused(self):
        self.switch_on("local-one")
        kept = self.board.open_prompt("local-one", "request-k", QUESTION, "Kept?", prompt_id="clarify-k")
        self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(3))
        self.board.close_prompt("local-one", "request-a")
        self.assertEqual(self.board.prompts_of("local-one"), (kept,))
        self.assertEqual(self.board.open_prompts("local-one", "request-b", QUESTION, self.batch(1, "srq-b"))[0].number, 5)

    def test_a_session_switched_off_takes_every_question_of_its_batch(self):
        self.switch_on("local-one")
        self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(3))
        self.board.switch_off("local-one")
        self.assertEqual([self.board.prompt(number) for number in (1, 2, 3)], [None, None, None])

    def test_a_batch_past_the_cap_is_refused_whole(self):
        self.switch_on("local-one")
        for index in range(session_board.MAXIMUM_OPEN_PROMPTS - 2):
            self.board.open_prompt("local-one", f"request-{index}", QUESTION, "Which?", prompt_id=f"clarify-{index}")
        with self.assertRaises(session_board.BoardFullError):
            self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(3))
        self.assertEqual(len(self.board.prompts_of("local-one")), session_board.MAXIMUM_OPEN_PROMPTS - 2)
        self.assertEqual(len(self.board.open_prompts("local-one", "request-b", QUESTION, self.batch(2))), 2)
        self.assertEqual(self.board.prompts_of("local-one")[-1].number, session_board.MAXIMUM_OPEN_PROMPTS)

    def test_a_batch_already_numbered_is_refused_under_another_request_id(self):
        self.switch_on("local-one")
        self.board.open_prompts("local-one", "request-a", QUESTION, self.batch(2))
        with self.assertRaises(session_board.DuplicatePromptError):
            self.board.open_prompts("local-one", "request-b", QUESTION, self.batch(2))
        self.assertEqual(len(self.board.prompts_of("local-one")), 2)


if __name__ == "__main__":
    unittest.main()
