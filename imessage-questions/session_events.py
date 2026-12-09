"""The bodies of the session events posted to the listener's `POST /imessage/session`.

The contract is the listener's (`docs/session-commands.md`, "The events"): four events, each
a JSON object of strings. `session_on` names the session's answer mode in `answers`: what a
text may answer its questions with, typed at the Mac and never by text.
"""

from __future__ import annotations

# `/text on`: a text may only pick one of a question's choices. `/text on words`: words too.
ANSWERS_CHOICES = "choices"
ANSWERS_WORDS = "words"

# Hermes's kind of a wait on a person -> the listener's kind of prompt. Only these two are
# posted: a sudo password, a secret or a vault prompt stays on the Mac.
PROMPT_KINDS = {"approval": "approval", "clarify": "question"}


def prompt_closed(session_id: str, request_id: str) -> dict[str, str]:
    """A prompt's wait ended, however it ended."""
    return {"event": "prompt_closed", "request_id": request_id, "session_id": session_id}


def prompt_opened(session_id: str, request_id: str, kind: str, text: str) -> dict[str, str]:
    """A prompt a switched-on session is waiting on: `question` or `approval`, with its redacted text."""
    return {"event": "prompt_opened", "kind": kind, "request_id": request_id, "session_id": session_id, "text": text}


def session_off(session_id: str) -> dict[str, str]:
    """A session switched off, ended, or left behind by the plugin's unload."""
    return {"event": "session_off", "session_id": session_id}


def session_on(session_id: str, profile: str, label: str, answers: str) -> dict[str, str]:
    """A session switched on at the Mac, with the profile that runs it, a short label and its answer mode."""
    return {"answers": answers, "event": "session_on", "label": label, "profile": profile, "session_id": session_id}
