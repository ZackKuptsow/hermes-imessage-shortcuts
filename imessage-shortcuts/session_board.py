"""The board: the switched-on sessions, and each open prompt under its number.

Only the listener's event route changes it (`POST /imessage/session`, posted by the
`imessage-questions` plugin of the profile whose sessions ask); a session command only reads
it, so no text can put a session or a prompt here. It lives in memory: a restart empties it,
and the sessions are switched on again at the Mac.

It is bounded: at most MAXIMUM_SESSIONS switched-on sessions and MAXIMUM_OPEN_PROMPTS open
prompts, past which a new one is refused rather than an old one dropped. A session switched
off takes its prompts with it. Session numbers and prompt numbers are separate, and neither is
reused while the process lives (BOARD is one per process), so a reply meant for a prompt that
has since closed cannot land on a later one (the design note's "Calls this draft made").

The listener touches it from the gateway's event loop alone, so it holds no lock.
"""

from __future__ import annotations

import enum
import itertools
from dataclasses import dataclass, replace

MAXIMUM_OPEN_PROMPTS = 16
MAXIMUM_SESSIONS = 8


class PromptKind(enum.Enum):
    """What an open prompt waits on: a command to approve, or a question to answer."""

    APPROVAL = "approval"
    QUESTION = "question"


class BoardRefusal(Exception):
    """An event the board will not apply; the message names no session, prompt or label."""


class BoardFullError(BoardRefusal):
    """A new session or prompt past the board's cap."""


class DuplicatePromptError(BoardRefusal):
    """A prompt already open under the same request id."""


class SessionNotOnError(BoardRefusal):
    """An event about a session that is not switched on."""


@dataclass(frozen=True)
class SwitchedOnSession:
    """One session switched on at the Mac: its list number, its id, its profile and its label."""

    number: int
    session_id: str
    profile: str
    label: str


@dataclass(frozen=True)
class OpenPrompt:
    """One prompt a switched-on session waits on, under the number its text carries."""

    number: int
    session_id: str
    request_id: str
    kind: PromptKind
    text: str


class SessionBoard:
    """The switched-on sessions and their open prompts."""

    def __init__(self) -> None:
        self._prompt_numbers = itertools.count(1)
        self._prompts: dict[int, OpenPrompt] = {}
        self._session_numbers = itertools.count(1)
        self._sessions: dict[str, SwitchedOnSession] = {}

    def switch_on(self, session_id: str, profile: str, label: str) -> SwitchedOnSession:
        """Put a session on the board, or take a new profile and label for one already on.

        Raises:
            BoardFullError: a new session while MAXIMUM_SESSIONS are on.
        """
        known = self._sessions.get(session_id)
        if known is not None:
            updated = replace(known, label=label, profile=profile)
        elif len(self._sessions) >= MAXIMUM_SESSIONS:
            raise BoardFullError(f"the board already holds {MAXIMUM_SESSIONS} sessions")
        else:
            updated = SwitchedOnSession(number=next(self._session_numbers), session_id=session_id,
                                        profile=profile, label=label)
        self._sessions[session_id] = updated
        return updated

    def switch_off(self, session_id: str) -> None:
        """Take a session off the board, with every prompt it had open.

        Raises:
            SessionNotOnError: the session is not on the board.
        """
        self._require_on(session_id)
        del self._sessions[session_id]
        for prompt in self.prompts_of(session_id):
            del self._prompts[prompt.number]

    def open_prompt(self, session_id: str, request_id: str, kind: PromptKind, text: str) -> OpenPrompt:
        """Open a prompt for a switched-on session under the next prompt number.

        Raises:
            SessionNotOnError: the session is not on the board.
            DuplicatePromptError: the session already has a prompt open under *request_id*.
            BoardFullError: MAXIMUM_OPEN_PROMPTS are already open.
        """
        self._require_on(session_id)
        if any(prompt.request_id == request_id for prompt in self.prompts_of(session_id)):
            raise DuplicatePromptError("that prompt is already open")
        if len(self._prompts) >= MAXIMUM_OPEN_PROMPTS:
            raise BoardFullError(f"the board already holds {MAXIMUM_OPEN_PROMPTS} open prompts")
        prompt = OpenPrompt(number=next(self._prompt_numbers), session_id=session_id, request_id=request_id,
                            kind=kind, text=text)
        self._prompts[prompt.number] = prompt
        return prompt

    def close_prompt(self, session_id: str, request_id: str) -> None:
        """Take a session's prompt off the board; one that is not open changes nothing.

        Raises:
            SessionNotOnError: the session is not on the board.
        """
        self._require_on(session_id)
        for prompt in self.prompts_of(session_id):
            if prompt.request_id == request_id:
                del self._prompts[prompt.number]

    def forget_prompt(self, number: int) -> None:
        """Take prompt *number* off the board, as when its text could not be sent."""
        self._prompts.pop(number, None)

    def prompt(self, number: int) -> OpenPrompt | None:
        """The open prompt under *number*, or None."""
        return self._prompts.get(number)

    def prompts_of(self, session_id: str) -> tuple[OpenPrompt, ...]:
        """A session's open prompts, by number."""
        return tuple(prompt for number, prompt in sorted(self._prompts.items()) if prompt.session_id == session_id)

    def session(self, number: int) -> SwitchedOnSession | None:
        """The switched-on session listed under *number*, or None."""
        return next((session for session in self._sessions.values() if session.number == number), None)

    def session_for(self, session_id: str) -> SwitchedOnSession | None:
        """The switched-on session with id *session_id*, or None."""
        return self._sessions.get(session_id)

    def sessions(self) -> tuple[SwitchedOnSession, ...]:
        """The switched-on sessions, by list number."""
        return tuple(sorted(self._sessions.values(), key=lambda session: session.number))

    def _require_on(self, session_id: str) -> None:
        if session_id not in self._sessions:
            raise SessionNotOnError("that session is not switched on")


# One per process, so no number is reused while it lives: the listener reads it through the module.
BOARD = SessionBoard()
