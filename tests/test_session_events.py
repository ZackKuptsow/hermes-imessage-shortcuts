"""The body of `POST /imessage/session`: one of four events, read before the board sees it."""

from __future__ import annotations

import json
import unittest

from support import plugin_module

inbound = plugin_module("inbound")
session_board = plugin_module("session_board")

EVENTS = {
    "session_on": {"event": "session_on", "session_id": "local-one", "profile": "default", "label": "dotfiles"},
    "session_off": {"event": "session_off", "session_id": "local-one"},
    "prompt_opened": {"event": "prompt_opened", "session_id": "local-one", "request_id": "request-a",
                      "kind": "question", "text": "Which branch?"},
    "prompt_closed": {"event": "prompt_closed", "session_id": "local-one", "request_id": "request-a"},
}


def body(name: str, **changes: object) -> bytes:
    document = {**EVENTS[name], **changes}
    return json.dumps({key: value for key, value in document.items() if value is not ...}).encode()


class ParseSessionEventTest(unittest.TestCase):
    def test_reads_each_of_the_four_events(self):
        self.assertEqual(inbound.parse_session_event(body("session_on")),
                         inbound.SessionOn(session_id="local-one", profile="default", label="dotfiles"))
        self.assertEqual(inbound.parse_session_event(body("session_off")), inbound.SessionOff(session_id="local-one"))
        self.assertEqual(inbound.parse_session_event(body("prompt_opened")),
                         inbound.PromptOpened(session_id="local-one", request_id="request-a",
                                              kind=session_board.PromptKind.QUESTION, text="Which branch?"))
        self.assertEqual(inbound.parse_session_event(body("prompt_opened", kind="approval")).kind,
                         session_board.PromptKind.APPROVAL)
        self.assertEqual(inbound.parse_session_event(body("prompt_closed")),
                         inbound.PromptClosed(session_id="local-one", request_id="request-a"))

    def test_a_session_on_with_no_answers_field_takes_choices_only(self):
        self.assertIs(inbound.parse_session_event(body("session_on")).answers, session_board.AnswerMode.CHOICES)

    def test_a_prompt_closed_carries_the_sessions_outcome_word_when_it_has_one(self):
        self.assertEqual(inbound.parse_session_event(body("prompt_closed")).outcome, "")
        for word in ("submitted", "once", "deny", "timeout", "timed_out", "transport_unreachable", "unknown", "a" * 40):
            with self.subTest(word=word):
                self.assertEqual(inbound.parse_session_event(body("prompt_closed", outcome=word)),
                                 inbound.PromptClosed(session_id="local-one", request_id="request-a", outcome=word))

    def test_a_malformed_outcome_is_refused_without_quoting_it(self):
        for value in ("", "Timeout", " once", "once!", "a" * 41, "d\u00e9j\u00e0", "once\n", None, 1, True, ["once"]):
            with self.subTest(value=value), self.assertRaises(inbound.MalformedMessageError) as refused:
                inbound.parse_session_event(body("prompt_closed", outcome=value))
            self.assertIn("'outcome'", str(refused.exception))
            self.assertNotIn("Timeout", str(refused.exception))

    def test_the_outcome_field_of_any_other_event_is_ignored(self):
        self.assertEqual(inbound.parse_session_event(body("session_off", outcome="Not A Word")),
                         inbound.SessionOff(session_id="local-one"))

    def test_a_session_on_names_choices_or_words_and_nothing_else(self):
        self.assertIs(inbound.parse_session_event(body("session_on", answers="choices")).answers,
                      session_board.AnswerMode.CHOICES)
        self.assertIs(inbound.parse_session_event(body("session_on", answers="words")).answers,
                      session_board.AnswerMode.WORDS)
        for value in ("Words", "free", "", " words", None, 1, True, ["words"]):
            with self.subTest(value=value), self.assertRaises(inbound.MalformedMessageError) as refused:
                inbound.parse_session_event(body("session_on", answers=value))
            self.assertIn("'answers'", str(refused.exception))

    def test_the_answers_field_of_any_other_event_is_ignored(self):
        self.assertEqual(inbound.parse_session_event(body("session_off", answers="anything")),
                         inbound.SessionOff(session_id="local-one"))

    def test_a_blank_label_is_taken_and_extra_fields_are_ignored(self):
        self.assertEqual(inbound.parse_session_event(body("session_on", label="", extra="ignored")).label, "")

    def test_refuses_an_unknown_event_or_kind(self):
        for raw in (body("session_off", event="session_create"), body("session_off", event="SESSION_OFF"),
                    body("session_off", event=...), body("prompt_opened", kind="sudo"),
                    body("prompt_opened", kind="clarify"), body("prompt_opened", kind="Question")):
            with self.subTest(raw=raw[:60]), self.assertRaises(inbound.MalformedMessageError):
                inbound.parse_session_event(raw)

    def test_refuses_a_missing_or_non_string_field(self):
        for name, document in EVENTS.items():
            for field in document:
                for value in (..., None, 5, ["x"]):
                    with self.subTest(event=name, field=field, value=value), \
                            self.assertRaises(inbound.MalformedMessageError):
                        inbound.parse_session_event(body(name, **{field: value}))

    def test_refuses_an_empty_id_or_profile(self):
        cases = [("session_on", "session_id"), ("session_on", "profile"), ("session_off", "session_id"),
                 ("prompt_opened", "session_id"), ("prompt_opened", "request_id"), ("prompt_closed", "session_id"),
                 ("prompt_closed", "request_id")]
        for name, field in cases:
            for empty in ("", "  "):
                with self.subTest(event=name, field=field, value=empty), \
                        self.assertRaises(inbound.MalformedMessageError):
                    inbound.parse_session_event(body(name, **{field: empty}))

    def test_refuses_a_prompt_with_no_words(self):
        for text in ("", " \n\t"):
            with self.subTest(text=text), self.assertRaises(inbound.MalformedMessageError):
                inbound.parse_session_event(body("prompt_opened", text=text))

    def test_refuses_a_nul_or_a_lone_surrogate_in_any_field(self):
        for name, document in EVENTS.items():
            for field in document:
                if field == "event" or (field == "kind"):
                    continue
                for bad in ("x\x00y", "x\ud800y"):
                    with self.subTest(event=name, field=field, bad=repr(bad)), \
                            self.assertRaises(inbound.MalformedMessageError):
                        inbound.parse_session_event(body(name, **{field: bad}))

    def test_refuses_what_is_not_a_json_object(self):
        for raw in (b"{not json", b"\xff\xfe", json.dumps(["session_off"]).encode(), b"x" * 70_000):
            with self.subTest(raw=raw[:20]), self.assertRaises(inbound.MalformedMessageError):
                inbound.parse_session_event(raw)

    def test_a_refusal_never_quotes_the_body(self):
        secret_words = "rm -rf the-secret-folder"
        for raw in (body("prompt_opened", kind="secret-kind", text=secret_words),
                    body("prompt_opened", request_id="", text=secret_words),
                    body("prompt_opened", text=f"{secret_words}\x00")):
            with self.subTest(raw=raw[:40]), self.assertRaises(inbound.MalformedMessageError) as refused:
                inbound.parse_session_event(raw)
            self.assertNotIn("secret", str(refused.exception))
            self.assertNotIn("local-one", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
