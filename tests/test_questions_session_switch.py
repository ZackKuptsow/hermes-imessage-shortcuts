"""`imessage-questions`: `/text on`, `/text off` and `/text`, typed in a session at the Mac.

Runs under any Python: the command takes the listener's post as an argument, so nothing here
needs Hermes or a listener.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable

from support import questions_plugin_module

listener_client = questions_plugin_module("listener_client")
settings_module = questions_plugin_module("settings")
switched_on_module = questions_plugin_module("switched_on")
text_command = questions_plugin_module("text_command")

LABEL = "dotfiles-label"
LOCAL = "local"  # Hermes's platform value for a session the gateway hosts (CLI, TUI, Desktop)
PROFILE = "coder"
SECRET = "q" * 40
SESSION_ID = "local-0123456789abcdef"
ON_CHOICES = "Texts are on for this session: a text can pick one of a question's choices, never send words."
ON_WORDS = "Texts are on for this session: a text can pick one of a question's choices or answer in words."
USAGE = ("Type /text on (a text picks a choice), /text on words (or answers in words), /text off, or /text alone "
         "for this session's state.")


def saved(**values: object) -> Callable[[str, object], object]:
    """Stands in for Hermes's `ctx.get_config`: the saved value, else the default."""
    return lambda key, default=None: values.get(key, default)


class RecordingPost:
    """Stands in for `listener_client.post_session_event`: records each event and answers as told."""

    def __init__(self):
        self.answer: int | Exception = 202
        self.posted: list[tuple[object, dict]] = []

    def __call__(self, settings: object, event: dict) -> int:
        self.posted.append((settings, dict(event)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class TextCommandTest(unittest.TestCase):
    def setUp(self):
        self.post = RecordingPost()
        self.saved_settings: dict = {"port": 9000}
        self.secret = SECRET
        self.session_folder = LABEL
        self.switched_on = switched_on_module.SwitchedOnSessions()
        self.command = text_command.TextCommand(
            post_event=self.post,
            profile_name=lambda: PROFILE,
            read_settings=lambda: settings_module.read_settings(saved(**self.saved_settings), self.secret),
            session_label=lambda: self.session_folder,
            switched_on=self.switched_on)

    def text(self, arguments: str, session_id: str = SESSION_ID, platform: str = LOCAL) -> str:
        return self.command.handle(arguments, session_id=session_id, platform=platform)

    def test_on_posts_the_session_with_its_profile_and_label_and_a_202_switches_it_on(self):
        reply = self.text("on")
        ((settings, event),) = self.post.posted
        self.assertEqual(event, {"event": "session_on", "session_id": SESSION_ID, "profile": PROFILE, "label": LABEL,
                                 "answers": "choices"})
        self.assertEqual((settings.port, settings.secret), (9000, SECRET))
        self.assertEqual(reply, ON_CHOICES)
        self.assertIsNotNone(self.switched_on.settings_for(SESSION_ID))
        self.assertEqual(self.switched_on.answers_for(SESSION_ID), "choices")

    def test_on_words_posts_the_words_mode_and_a_202_switches_it_on_with_words(self):
        reply = self.text("on words")
        ((_, event),) = self.post.posted
        self.assertEqual(event, {"event": "session_on", "session_id": SESSION_ID, "profile": PROFILE, "label": LABEL,
                                 "answers": "words"})
        self.assertEqual(reply, ON_WORDS)
        self.assertEqual(self.switched_on.answers_for(SESSION_ID), "words")

    def test_either_typed_again_replaces_the_other(self):
        self.assertEqual(self.text("on words"), ON_WORDS)
        self.assertEqual(self.text("on"), ON_CHOICES)
        self.assertEqual(self.switched_on.answers_for(SESSION_ID), "choices")
        self.assertEqual(self.text(""), ON_CHOICES)
        self.assertEqual(self.text("ON  Words "), ON_WORDS)
        self.assertEqual(self.text(""), ON_WORDS)
        self.assertEqual([event["answers"] for _, event in self.post.posted], ["words", "choices", "words"])

    def test_on_words_is_refused_as_on_is_and_leaves_the_session_off(self):
        self.post.answer = 409
        with self.assertLogs("imessage_questions", level="WARNING"):
            self.assertEqual(self.text("on words"), "Texts stay off for this session: the listener answered 409.")
        self.assertEqual((self.switched_on.settings_for(SESSION_ID), self.switched_on.answers_for(SESSION_ID)),
                         (None, None))
        self.post.answer = 202
        self.text("on words")
        self.post.answer = 503
        with self.assertLogs("imessage_questions", level="WARNING"):
            self.text("on")
        self.assertIsNone(self.switched_on.answers_for(SESSION_ID))
        self.assertEqual(self.text(""), "Texts are off for this session.")

    def test_any_other_answer_leaves_the_session_off_and_the_reply_names_the_status(self):
        for status in (204, 400, 401, 403, 409, 502, 503, 307):
            self.post.answer = status
            with self.subTest(status=status), self.assertLogs("imessage_questions", level="WARNING"):
                reply = self.text("on")
            self.assertEqual(reply, f"Texts stay off for this session: the listener answered {status}.")
            self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_a_404_says_session_control_is_off_in_the_texting_profile(self):
        self.post.answer = 404
        with self.assertLogs("imessage_questions", level="WARNING"):
            reply = self.text("on")
        self.assertEqual(reply, "Texts stay off for this session: session control is off in the texting profile "
                                "(the listener answered 404).")
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_a_listener_that_cannot_be_reached_leaves_the_session_off(self):
        self.post.answer = listener_client.ListenerUnreachableError("the listener could not be reached (URLError)")
        with self.assertLogs("imessage_questions", level="WARNING") as logged:
            reply = self.text("on")
        self.assertEqual(reply, "Texts stay off for this session: the listener could not be reached.")
        self.assertIn("(URLError)", logged.output[0])
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_settings_it_cannot_serve_with_post_nothing_and_leave_the_session_off(self):
        self.secret = "short-secret"
        with self.assertLogs("imessage_questions", level="ERROR") as logged:
            reply = self.text("on")
        self.assertEqual(reply, "Texts stay off for this session: this profile's imessage-questions settings were "
                                "refused, and the log says why.")
        self.assertIn("IMESSAGE_QUESTIONS_SECRET", logged.output[0])
        self.assertEqual((self.post.posted, self.switched_on.settings_for(SESSION_ID)), ([], None))

    def test_only_a_session_the_gateway_hosts_can_be_switched_on(self):
        for platform in ("telegram", "cli", "imessage_shortcuts", ""):
            for arguments in ("on", "on words"):
                with self.subTest(platform=platform, arguments=arguments):
                    reply = self.text(arguments, platform=platform)
                self.assertEqual(reply, "Texts stay off: only a session at the Mac (CLI, TUI or Desktop) can be "
                                        "switched on.")
        self.assertEqual((self.post.posted, self.switched_on.settings_for(SESSION_ID)), ([], None))

    def test_without_a_session_nothing_is_posted(self):
        for arguments in ("on", "on words", "off"):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.text(arguments, session_id=""),
                                 "Texts stay off: Hermes did not say which session this is.")
        self.assertEqual(self.post.posted, [])

    def test_on_again_posts_again_and_a_refusal_then_switches_the_session_off(self):
        self.text("on")
        self.post.answer = 503
        with self.assertLogs("imessage_questions", level="WARNING"):
            self.text("on")
        self.assertEqual([event["event"] for _, event in self.post.posted], ["session_on", "session_on", "session_off"])
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    # --- a switch typed again that is not taken: the listener is told the session is off ---------

    def test_a_failed_re_switch_also_posts_session_off_to_the_listener_it_was_on_with(self):
        failures = {409: "Texts stay off for this session: the listener answered 409.",
                    503: "Texts stay off for this session: the listener answered 503.",
                    404: "Texts stay off for this session: session control is off in the texting profile "
                         "(the listener answered 404)."}
        for status, reply in failures.items():
            with self.subTest(status=status):
                self.post.answer, self.saved_settings = 202, {"port": 9000}
                self.text("on words")
                self.saved_settings = {"port": 9100}
                self.post.answer = status
                self.post.posted.clear()
                with self.assertLogs("imessage_questions", level="WARNING"):
                    self.assertEqual(self.text("on"), reply)
                self.assertEqual([(settings.port, event) for settings, event in self.post.posted], [
                    (9100, {"event": "session_on", "session_id": SESSION_ID, "profile": PROFILE, "label": LABEL,
                            "answers": "choices"}),
                    (9000, {"event": "session_off", "session_id": SESSION_ID})])
                self.assertIsNone(self.switched_on.answers_for(SESSION_ID))

    def test_a_re_switch_to_an_unreachable_listener_still_tries_session_off_and_says_it_could_not_be_reached(self):
        self.text("on words")
        self.post.answer = listener_client.ListenerUnreachableError("the listener could not be reached (URLError)")
        with self.assertLogs("imessage_questions", level="WARNING"):
            self.assertEqual(self.text("on"), "Texts stay off for this session: the listener could not be reached.")
        self.assertEqual([event["event"] for _, event in self.post.posted], ["session_on", "session_on", "session_off"])
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_a_re_switch_with_settings_now_refused_tells_the_listener_it_was_on_with(self):
        self.text("on words")
        self.secret = "short-secret"
        with self.assertLogs("imessage_questions", level="ERROR"):
            self.assertEqual(self.text("on"), "Texts stay off for this session: this profile's imessage-questions "
                                              "settings were refused, and the log says why.")
        self.assertEqual([(settings.secret, event["event"]) for settings, event in self.post.posted],
                         [(SECRET, "session_on"), (SECRET, "session_off")])

    def test_a_failed_first_switch_posts_nothing_more(self):
        for answer in (409, 404, 503, listener_client.ListenerUnreachableError("the listener could not be reached")):
            with self.subTest(answer=answer):
                self.post.answer = answer
                self.post.posted.clear()
                with self.assertLogs("imessage_questions", level="WARNING"):
                    self.text("on words")
                self.assertEqual([event["event"] for _, event in self.post.posted], ["session_on"])
        self.secret = "short-secret"
        self.post.posted.clear()
        with self.assertLogs("imessage_questions", level="ERROR"):
            self.text("on")
        self.assertEqual(self.post.posted, [])

    def test_a_taken_re_switch_posts_no_session_off(self):
        self.text("on words")
        self.text("on")
        self.assertEqual([event["event"] for _, event in self.post.posted], ["session_on", "session_on"])

    def test_off_posts_session_off_and_switches_the_session_off_whatever_the_listener_answers(self):
        answers = (202, 204, 404, 502, listener_client.ListenerUnreachableError("the listener could not be reached (URLError)"))
        replies = ("Texts are off for this session (the listener answered 202).",
                   "Texts are off for this session (the listener answered 204).",
                   "Texts are off for this session (the listener answered 404).",
                   "Texts are off for this session (the listener answered 502).",
                   "Texts are off for this session (the listener could not be reached).")
        for answer, expected in zip(answers, replies, strict=True):
            self.post.answer = 202
            self.text("on")
            self.post.answer = answer
            with self.subTest(answer=answer), self.assertLogs("imessage_questions", level="INFO"):
                self.assertEqual(self.text("off"), expected)
                self.assertEqual(self.post.posted[-1][1], {"event": "session_off", "session_id": SESSION_ID})
                self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_off_reaches_the_listener_the_session_was_switched_on_with(self):
        self.text("on")
        self.saved_settings = {"port": 9100}
        self.text("off")
        self.assertEqual(self.post.posted[-1][0].port, 9000)

    def test_off_for_a_session_that_is_not_on_still_tells_the_listener(self):
        self.assertEqual(self.text("off"), "Texts are off for this session (the listener answered 202).")
        self.assertEqual(self.post.posted[0][1], {"event": "session_off", "session_id": SESSION_ID})

    def test_off_with_settings_it_cannot_serve_with_switches_off_and_says_the_listener_was_not_told(self):
        self.secret = "short-secret"
        with self.assertLogs("imessage_questions", level="ERROR"):
            reply = self.text("off")
        self.assertEqual(reply, "Texts are off for this session (the listener was not told: this profile's "
                                "imessage-questions settings were refused).")
        self.assertEqual(self.post.posted, [])

    def test_the_command_alone_says_whether_texts_are_on_and_posts_nothing(self):
        self.assertEqual(self.text(""), "Texts are off for this session.")
        self.text("on")
        self.assertEqual(self.text("  "), ON_CHOICES)
        self.assertEqual(self.text("", session_id="local-another"), "Texts are off for this session.")
        self.assertEqual(len(self.post.posted), 1)

    def test_the_word_is_read_without_case_or_surrounding_space(self):
        self.assertEqual(self.text("  ON \n"), ON_CHOICES)
        self.text(" Off")
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))

    def test_anything_else_gets_the_usage_line_and_changes_nothing(self):
        for arguments in ("yes", "on now", "of", "/text on", "status", "words", "on word", "on words now", "off words",
                          "on choices", "onwords"):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.text(arguments), USAGE)
        self.assertEqual((self.post.posted, self.switched_on.settings_for(SESSION_ID)), ([], None))

    def test_a_session_with_no_folder_is_labelled_by_where_it_runs(self):
        self.session_folder = ""
        self.text("on")
        self.assertEqual(self.post.posted[0][1]["label"], LOCAL)

    def test_replies_and_logs_never_name_the_session_its_label_or_the_secret(self):
        with self.assertLogs("imessage_questions", level="DEBUG") as logged:
            replies = [self.text("on"), self.text("on words")]
            self.post.answer = 409
            replies.append(self.text("on"))
            self.post.answer = listener_client.ListenerUnreachableError("the listener could not be reached (URLError)")
            replies += [self.text("on"), self.text("off"), self.text("")]
        for line in logged.output + replies:
            for kept_out in (SESSION_ID, LABEL, SECRET, PROFILE):
                with self.subTest(line=line, kept_out=kept_out):
                    self.assertNotIn(kept_out, line)


class SwitchedOnSessionsTest(unittest.TestCase):
    def setUp(self):
        self.sessions = switched_on_module.SwitchedOnSessions()
        self.settings = settings_module.read_settings(saved(), SECRET)

    def test_a_session_switched_on_keeps_the_settings_it_was_switched_on_with(self):
        self.sessions.switch_on(SESSION_ID, self.settings)
        self.assertIs(self.sessions.settings_for(SESSION_ID), self.settings)
        self.assertIsNone(self.sessions.settings_for("local-another"))

    def test_a_session_keeps_its_answer_mode_choices_unless_switched_on_with_words(self):
        self.sessions.switch_on(SESSION_ID, self.settings)
        self.sessions.switch_on("local-another", self.settings, "words")
        self.assertEqual((self.sessions.answers_for(SESSION_ID), self.sessions.answers_for("local-another")),
                         ("choices", "words"))
        self.sessions.switch_off("local-another")
        self.assertIsNone(self.sessions.answers_for("local-another"))

    def test_an_empty_session_id_is_never_switched_on(self):
        self.sessions.switch_on("", self.settings)
        self.assertIsNone(self.sessions.settings_for(""))

    def test_switching_off_returns_its_settings_once(self):
        self.sessions.switch_on(SESSION_ID, self.settings)
        self.assertIs(self.sessions.switch_off(SESSION_ID), self.settings)
        self.assertIsNone(self.sessions.switch_off(SESSION_ID))

    def test_switching_every_session_off_hands_back_each_one_once(self):
        self.sessions.switch_on(SESSION_ID, self.settings)
        self.sessions.switch_on("local-another", self.settings)
        self.assertEqual(sorted(session for session, _ in self.sessions.switch_off_all()), [SESSION_ID, "local-another"])
        self.assertEqual(self.sessions.switch_off_all(), [])


if __name__ == "__main__":
    unittest.main()
