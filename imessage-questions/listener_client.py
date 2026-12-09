"""Posts to the texting plugin's listener on the loopback address: a question, or a session event.

Each request carries the question secret, so it goes straight to the listener and nowhere
else: no proxy from the environment or the system settings, and no redirect followed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from http import HTTPStatus

from .settings import AskingSettings

IPV6_SEPARATOR = ":"
QUESTION_PATH = "/imessage/question"
# The listener answers once imsg has: up to 60 seconds for each 4,000 characters it sends.
REQUEST_TIMEOUT_SECONDS = 150
SECRET_HEADER = "X-Hermes-Secret"  # noqa: S105 -- a header name, not a secret
SESSION_PATH = "/imessage/session"


class ListenerUnreachableError(Exception):
    """No answer came from the listener; the message names the error's type, never what was posted."""


class QuestionNotSentError(Exception):
    """The listener did not text the question; the message holds a status or an error's type, never the question."""


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Answer every redirect with its own status as an error: urllib would resend the secret header."""

    def redirect_request(self, *_: object, **__: object) -> None:
        """Follow nothing: given no new request, urllib raises the redirect's status as an HTTPError."""


def listener_url(host: str, port: int, path: str) -> str:
    """One of the listener's routes; an IPv6 host goes in brackets."""
    bracketed = f"[{host}]" if IPV6_SEPARATOR in host else host
    return f"http://{bracketed}:{port}{path}"


def question_url(host: str, port: int) -> str:
    """The question route's address."""
    return listener_url(host, port, QUESTION_PATH)


def post_question(settings: AskingSettings, question: str, session: str) -> None:
    """Post one question for the listener to text.

    Args:
        settings: the listener's loopback address and the question secret.
        question: what the session asked.
        session: a short label for the session that asked; may be blank.

    Raises:
        QuestionNotSentError: the listener could not be reached, or answered anything but 202.
    """
    try:
        status = _post_json(settings, QUESTION_PATH, {"question": question, "session": session})
    except ListenerUnreachableError as error:
        raise QuestionNotSentError(str(error)) from error
    if status != HTTPStatus.ACCEPTED:
        raise QuestionNotSentError(f"the listener answered {status}")


def post_session_event(settings: AskingSettings, event: Mapping[str, str]) -> int:
    """Post one session event and return the listener's status, whatever it is.

    Raises:
        ListenerUnreachableError: no answer came back.
    """
    return _post_json(settings, SESSION_PATH, event)


def _post_json(settings: AskingSettings, path: str, body: Mapping[str, str]) -> int:
    """POST *body* as JSON to the listener's *path* with the secret, and return the status of its answer.

    Raises:
        ListenerUnreachableError: the connection failed or timed out.
    """
    # The scheme is fixed in `listener_url`, and the settings refuse any host off the loopback address.
    request = urllib.request.Request(
        listener_url(settings.host, settings.port, path),
        data=json.dumps(dict(body)).encode("utf-8"),
        headers={"Content-Type": "application/json", SECRET_HEADER: settings.secret},
        method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), RefuseRedirects)
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code
    except (OSError, urllib.error.URLError) as error:
        raise ListenerUnreachableError(f"the listener could not be reached ({type(error).__name__})") from error
