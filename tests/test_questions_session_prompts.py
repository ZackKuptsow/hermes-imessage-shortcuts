"""`imessage-questions`: a switched-on session's prompts, posted to the listener off the agent's thread.

Runs under any Python: the hooks take the listener's post and the worker as arguments, so
nothing here needs Hermes or a listener.
"""

from __future__ import annotations

import threading
import unittest
from collections.abc import Callable

from support import questions_plugin_module

asking = questions_plugin_module("asking")
event_worker = questions_plugin_module("event_worker")
listener_client = questions_plugin_module("listener_client")
session_hooks = questions_plugin_module("session_hooks")
settings_module = questions_plugin_module("settings")
switched_on_module = questions_plugin_module("switched_on")
waiting_module = questions_plugin_module("waiting")

COMMAND = "rm -rf build/*.o && git push --force"
LABEL = "dotfiles-label"
QUESTION = "Which branch should the fix land on?"
REQUEST_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
SECRET = "q" * 40
SESSION_ID = "local-0123456789abcdef"
WAIT_SECONDS = 5


def saved(**values: object) -> Callable[[str, object], object]:
    """Stands in for Hermes's `ctx.get_config`: the saved value, else the default."""
    return lambda key, default=None: values.get(key, default)


class SerialWorkerTest(unittest.TestCase):
    def setUp(self):
        self.worker = event_worker.SerialWorker()

    def wait_for(self, done: threading.Event) -> None:
        self.assertTrue(done.wait(WAIT_SECONDS), "the worker never ran the job")

    def test_jobs_run_in_the_order_given_on_a_thread_of_their_own(self):
        ran: list[tuple[int, threading.Thread]] = []
        done = threading.Event()
        for number in range(5):
            self.worker.submit(lambda number=number: ran.append((number, threading.current_thread())))
        self.worker.submit(done.set)
        self.wait_for(done)
        self.assertEqual([number for number, _ in ran], [0, 1, 2, 3, 4])
        self.assertNotIn(threading.current_thread(), {thread for _, thread in ran})
        self.assertTrue(all(thread.daemon for _, thread in ran))  # a slow listener never holds Hermes open at exit

    def test_submitting_returns_while_an_earlier_job_is_still_running(self):
        release, finished = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        submitter = threading.Thread(daemon=True, target=lambda: (
            self.worker.submit(release.wait), self.worker.submit(finished.set)))
        submitter.start()
        submitter.join(WAIT_SECONDS)
        self.assertFalse(submitter.is_alive(), "submitting waited on the job before it")
        self.assertFalse(finished.is_set())
        release.set()
        self.wait_for(finished)

    def test_a_job_that_raises_is_logged_by_its_type_and_the_next_job_still_runs(self):
        done = threading.Event()

        def fails() -> None:
            raise RuntimeError("Which branch should the fix land on?")

        with self.assertLogs("imessage_questions", level="ERROR") as logged:
            self.worker.submit(fails)
            self.worker.submit(done.set)
            self.wait_for(done)
        self.assertIn("RuntimeError", logged.output[0])
        self.assertNotIn("Which branch", logged.output[0])


class FakeWorker:
    """Stands in for SerialWorker: it keeps each job, and the test decides when they run."""

    def __init__(self):
        self.jobs: list[Callable[[], None]] = []

    def submit(self, job: Callable[[], None]) -> None:
        self.jobs.append(job)

    def run_all(self) -> None:
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            job()


class FakeTimer:
    """Stands in for `threading.Timer`: it records, and the test decides when it fires."""

    def __init__(self, interval: float, function: Callable[[], None]):
        self.cancelled = False
        self.daemon = False
        self.function = function
        self.interval = interval

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.cancelled = True


class SessionHooksTest(unittest.TestCase):
    def setUp(self):
        self.timers: list[FakeTimer] = []
        self.questions_posted: list[tuple[object, str, str]] = []
        self.events_posted: list[tuple[object, dict]] = []
        self.answer: int | Exception = 202
        self.secret = SECRET
        self.switched_on = switched_on_module.SwitchedOnSessions()
        self.switched_on_settings = settings_module.read_settings(saved(port=9000), SECRET)
        self.switched_on.switch_on(SESSION_ID, self.switched_on_settings)
        self.worker = FakeWorker()
        questions = asking.QuestionHooks(
            post_question=lambda settings, question, label: self.questions_posted.append((settings, question, label)),
            read_settings=lambda: settings_module.read_settings(saved(delay_seconds=30, port=9100), self.secret),
            session_label=lambda: LABEL,
            waiting=waiting_module.WaitingQuestions(timer_factory=self.make_timer))
        self.hooks = session_hooks.SessionHooks(
            post_event=self.post_event, questions=questions, switched_on=self.switched_on, worker=self.worker)

    def make_timer(self, interval: float, function: Callable[[], None]) -> FakeTimer:
        self.timers.append(FakeTimer(interval, function))
        return self.timers[-1]

    def post_event(self, settings: object, event: dict) -> int:
        self.events_posted.append((settings, dict(event)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def request(self, **overrides: object) -> None:
        self.hooks.on_human_input_request(**{
            "kind": "clarify", "platform": "local", "prompt": QUESTION, "request_id": REQUEST_ID,
            "session_id": SESSION_ID, "session_key": "agent:main:local:dm:someone", **overrides})

    def resolved(self, request_id: str = REQUEST_ID, **overrides: object) -> None:
        self.hooks.on_human_input_resolved(**{
            "kind": "clarify", "outcome": "submitted", "request_id": request_id, "session_id": SESSION_ID, **overrides})

    def events(self) -> list[dict]:
        return [event for _, event in self.events_posted]

    def test_a_switched_on_sessions_question_is_handed_to_the_worker_at_once_and_posted_there(self):
        self.request()
        self.assertEqual((self.events_posted, len(self.worker.jobs)), ([], 1))  # nothing posted on the agent's thread
        self.worker.run_all()
        self.assertEqual(self.events(), [{"event": "prompt_opened", "session_id": SESSION_ID, "request_id": REQUEST_ID,
                                          "kind": "question", "text": QUESTION}])
        self.assertIs(self.events_posted[0][0], self.switched_on_settings)

    def test_a_switched_on_sessions_approval_is_posted_with_its_command(self):
        self.request(kind="approval", prompt=COMMAND)
        self.worker.run_all()
        self.assertEqual(self.events(), [{"event": "prompt_opened", "session_id": SESSION_ID, "request_id": REQUEST_ID,
                                          "kind": "approval", "text": COMMAND}])

    def test_a_switched_on_sessions_question_is_not_also_sent_after_the_delay(self):
        self.request()
        self.request(kind="approval", prompt=COMMAND, request_id="request-0002")
        self.assertEqual((self.timers, self.questions_posted), ([], []))

    def test_a_password_prompt_or_any_other_kind_is_never_posted(self):
        for kind in ("sudo", "secret", "vault.unlock", "", "Clarify"):
            with self.subTest(kind=kind):
                self.request(kind=kind, prompt="sudo password for zack")
        self.assertEqual((self.worker.jobs, self.timers, self.questions_posted), ([], [], []))

    def test_a_prompt_with_no_words_or_no_identifier_is_not_posted(self):
        self.request(prompt="  \n")
        self.request(request_id="")
        self.assertEqual((self.worker.jobs, self.timers), ([], []))

    def test_the_wait_ending_posts_prompt_closed_after_its_open(self):
        self.request()
        self.worker.run_all()
        self.resolved()
        self.worker.run_all()
        self.assertEqual([event["event"] for event in self.events()], ["prompt_opened", "prompt_closed"])
        self.assertEqual(self.events()[1], {"event": "prompt_closed", "session_id": SESSION_ID, "request_id": REQUEST_ID,
                                            "outcome": "submitted"})
        self.assertIs(self.events_posted[1][0], self.switched_on_settings)

    def test_the_close_carries_the_hooks_outcome_as_a_bounded_word(self):
        for word in ("once", "deny", "timeout", "cancelled", "timed_out", "transport_unreachable", "a" * 40):
            with self.subTest(word=word):
                self.events_posted.clear()
                self.request()
                self.resolved(outcome=word)
                self.worker.run_all()
                self.assertEqual(self.events()[1]["outcome"], word)

    def test_any_other_outcome_is_posted_as_unknown(self):
        for value in ("", "Timeout", " once", "once\n", "a" * 41, "d\u00e9j\u00e0", None, 7, ["once"], ...):
            with self.subTest(value=value):
                self.events_posted.clear()
                self.request()
                if value is ...:
                    self.hooks.on_human_input_resolved(kind="clarify", request_id=REQUEST_ID, session_id=SESSION_ID)
                else:
                    self.resolved(outcome=value)
                self.worker.run_all()
                self.assertEqual(self.events()[1]["outcome"], "unknown")

    def test_a_close_while_the_open_is_still_waiting_to_be_posted_goes_behind_it(self):
        self.request()
        self.resolved()
        self.worker.run_all()
        self.assertEqual([event["event"] for event in self.events()], ["prompt_opened", "prompt_closed"])

    def test_a_prompt_is_closed_once(self):
        self.request()
        self.resolved()
        self.resolved()
        self.worker.run_all()
        self.assertEqual([event["event"] for event in self.events()], ["prompt_opened", "prompt_closed"])

    def test_a_prompt_opened_before_its_session_was_switched_off_is_still_closed(self):
        self.request()
        self.switched_on.switch_off(SESSION_ID)
        self.resolved()
        self.worker.run_all()
        self.assertEqual([event["event"] for event in self.events()], ["prompt_opened", "prompt_closed"])

    def test_a_wait_that_never_opened_a_prompt_posts_no_close(self):
        self.request(kind="sudo", prompt="sudo password for zack")
        self.resolved(kind="sudo")
        self.resolved(request_id="never-asked")
        self.worker.run_all()
        self.assertEqual(self.events_posted, [])

    def test_a_session_not_switched_on_behaves_as_before_session_commands(self):
        self.request(session_id="local-not-switched-on")
        self.request(session_id="local-not-switched-on", kind="approval", prompt=COMMAND, request_id="request-0002")
        self.request(session_id="", request_id="request-0003")
        self.assertEqual([timer.interval for timer in self.timers], [30, 30])  # the two questions, after the delay
        self.timers[0].function()
        ((settings, question, label),) = self.questions_posted
        self.assertEqual((settings.port, question, label), (9100, QUESTION, LABEL))
        self.resolved(session_id="local-not-switched-on", request_id="request-0003")
        self.assertTrue(self.timers[1].cancelled)
        self.assertEqual((self.worker.jobs, self.events_posted), ([], []))

    def test_a_question_asked_before_the_session_was_switched_on_keeps_its_delayed_route(self):
        self.switched_on.switch_off(SESSION_ID)
        self.request()
        self.switched_on.switch_on(SESSION_ID, self.switched_on_settings)
        self.resolved()
        self.assertTrue(self.timers[0].cancelled)
        self.assertEqual(self.worker.jobs, [])

    def test_a_post_the_listener_did_not_take_is_logged_by_its_status_alone(self):
        self.answer = 502
        self.request()
        with self.assertLogs("imessage_questions", level="WARNING") as logged:
            self.worker.run_all()
        self.assertIn("prompt_opened", logged.output[0])
        self.assertIn("the listener answered 502", logged.output[0])

    def test_a_post_that_reached_no_listener_is_logged_by_the_errors_type_alone(self):
        self.answer = listener_client.ListenerUnreachableError("the listener could not be reached (URLError)")
        self.request()
        self.resolved()
        with self.assertLogs("imessage_questions", level="WARNING") as logged:
            self.worker.run_all()
        self.assertEqual(len(logged.output), 2)
        self.assertTrue(all("could not be reached (URLError)" in line for line in logged.output))

    def test_the_session_ending_switches_it_off_and_tells_the_listener(self):
        self.hooks.on_session_finalize(session_id=SESSION_ID, platform="local", reason="tui_close")
        self.assertIsNone(self.switched_on.settings_for(SESSION_ID))
        self.worker.run_all()
        self.assertEqual(self.events(), [{"event": "session_off", "session_id": SESSION_ID}])
        self.assertIs(self.events_posted[0][0], self.switched_on_settings)

    def test_the_end_of_a_session_that_is_not_on_posts_nothing(self):
        self.hooks.on_session_finalize(session_id="local-not-switched-on", platform="local", reason="tui_close")
        self.hooks.on_session_finalize(platform="gateway", reason="shutdown")
        self.assertEqual(self.worker.jobs, [])

    def test_unloading_switches_every_session_off_and_tells_the_listener(self):
        self.switched_on.switch_on("local-another", self.switched_on_settings)
        self.hooks.unload()
        self.worker.run_all()
        self.assertEqual(sorted(event["session_id"] for event in self.events()), [SESSION_ID, "local-another"])
        self.assertEqual({event["event"] for event in self.events()}, {"session_off"})
        self.assertEqual(self.switched_on.switch_off_all(), [])

    def test_the_log_never_holds_the_prompt_the_session_its_label_or_the_secret(self):
        with self.assertLogs("imessage_questions", level="DEBUG") as logged:
            self.request()
            self.request(kind="approval", prompt=COMMAND, request_id="request-0002")
            self.answer = 409
            self.worker.run_all()
            self.answer = listener_client.ListenerUnreachableError("the listener could not be reached (URLError)")
            self.resolved()
            self.hooks.on_session_finalize(session_id=SESSION_ID, platform="local", reason="tui_close")
            self.worker.run_all()
        self.assertGreaterEqual(len(logged.output), 4)  # every path that logs was taken
        for line in logged.output:
            for kept_out in (QUESTION, COMMAND, SESSION_ID, REQUEST_ID, LABEL, SECRET):
                with self.subTest(line=line, kept_out=kept_out):
                    self.assertNotIn(kept_out, line)

    def test_the_hooks_take_fields_a_later_hermes_adds(self):
        self.request(execution_generation=3, added_later="value")
        self.resolved(added_later="value")
        self.hooks.on_session_finalize(session_id=SESSION_ID, platform="local", reason="tui_close", added_later="v")
        self.worker.run_all()
        self.assertEqual([event["event"] for event in self.events()], ["prompt_opened", "prompt_closed", "session_off"])


if __name__ == "__main__":
    unittest.main()
