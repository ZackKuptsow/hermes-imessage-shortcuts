"""A switched-on session's prompts, and its end, told to the listener; every other session as before.

Hermes fires `on_human_input_request` when a session stops to wait on a person and
`on_human_input_resolved` when the wait ends, both with the session's id. For a session
switched on by `/text on`, a question (`clarify`) or an approval is posted at once as
`prompt_opened`, and its end as `prompt_closed`, from one worker so that the agent's thread
never waits on the listener and a close always follows its open. A password or any other
prompt is never posted. Every session that is not switched on goes to the delayed-question
hooks (`asking.py`) untouched.

`on_session_finalize`, which Hermes fires when a session ends, and the plugin's unload switch
the session off and post `session_off`. Nothing here logs a prompt, a session id, a label or
the secret: a failed post is logged by its status or its error's type.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from http import HTTPStatus
from typing import Protocol

from . import listener_client
from .asking import QuestionHooks
from .session_events import PROMPT_KINDS, prompt_closed, prompt_opened, session_off
from .settings import AskingSettings
from .switched_on import SwitchedOnSessions

LOG_PREFIX = "[imessage_questions]"

logger = logging.getLogger(__name__)


class Worker(Protocol):
    """What the hooks need of `event_worker.SerialWorker`."""

    def submit(self, job: Callable[[], None]) -> None: ...


class SessionHooks:
    """The hooks Hermes calls, routing each wait by whether its session is switched on."""

    def __init__(self, *, questions: QuestionHooks, switched_on: SwitchedOnSessions, worker: Worker,
                 post_event: Callable[[AskingSettings, Mapping[str, str]], int] = listener_client.post_session_event):
        """Take the collaborators Hermes supplies at registration.

        Args:
            questions: the delayed-question hooks, for every session that is not switched on.
            switched_on: the sessions switched on, shared with `/text`.
            worker: runs each post off the calling thread, in order.
            post_event: posts one session event and returns the listener's status; raises
                ListenerUnreachableError.
        """
        self._lock = threading.Lock()
        # request id -> (session id, settings) of each prompt whose open was handed to the worker.
        self._opened: dict[str, tuple[str, AskingSettings]] = {}
        self._post_event = post_event
        self._questions = questions
        self._switched_on = switched_on
        self._worker = worker

    def on_human_input_request(self, kind: str = "", request_id: str = "", prompt: str = "", session_id: str = "",
                               **kwargs: object) -> None:
        """A session is about to wait on a person: post its prompt if it is switched on, else as before."""
        settings = self._switched_on.settings_for(session_id)
        if settings is None:
            self._questions.on_human_input_request(kind=kind, request_id=request_id, prompt=prompt,
                                                   session_id=session_id, **kwargs)
            return
        prompt_kind = PROMPT_KINDS.get(kind)
        if prompt_kind is None or not request_id or not prompt.strip():
            return
        with self._lock:
            self._opened[request_id] = (session_id, settings)
        event = prompt_opened(session_id, request_id, prompt_kind, prompt)
        self._worker.submit(lambda: self._post(settings, event))

    def on_human_input_resolved(self, request_id: str = "", outcome: object = "", **kwargs: object) -> None:
        """The wait ended: close the prompt, with Hermes's outcome for it, if its open was posted; end any delayed question."""
        with self._lock:
            opened = self._opened.pop(request_id, None)
        if opened is not None:
            session_id, settings = opened
            event = prompt_closed(session_id, request_id, outcome)
            self._worker.submit(lambda: self._post(settings, event))
        self._questions.on_human_input_resolved(request_id=request_id, outcome=outcome, **kwargs)

    def on_session_finalize(self, session_id: str = "", **_: object) -> None:
        """A session ended: if it was switched on, it is switched off and the listener told."""
        settings = self._switched_on.switch_off(session_id)
        if settings is not None:
            self._tell_switched_off(session_id, settings)

    def unload(self) -> None:
        """The plugin is unloading: every switched-on session is switched off and the listener told."""
        for session_id, settings in self._switched_on.switch_off_all():
            self._tell_switched_off(session_id, settings)

    def _tell_switched_off(self, session_id: str, settings: AskingSettings) -> None:
        event = session_off(session_id)
        self._worker.submit(lambda: self._post(settings, event))

    def _post(self, settings: AskingSettings, event: Mapping[str, str]) -> None:
        """Post one event on the worker; a failure is logged by the event's kind and the status or error type."""
        try:
            status = self._post_event(settings, event)
        except listener_client.ListenerUnreachableError as error:
            logger.warning(f"{LOG_PREFIX} a session event ({event['event']}) was not posted: {error}")
            return
        if status != HTTPStatus.ACCEPTED:
            logger.warning(f"{LOG_PREFIX} a session event ({event['event']}) was not taken: "
                           f"the listener answered {status}")
