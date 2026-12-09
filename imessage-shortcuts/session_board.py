"""The board: the switched-on sessions, and each open prompt under its number.

Only the listener's event route changes it (`POST /imessage/session`, posted by the
`imessage-questions` plugin of the profile whose sessions ask); a session command only reads
it, so no text can put a session or a prompt here. It lives in memory: a restart empties it,
and the sessions are switched on again at the Mac.

It is bounded: at most MAXIMUM_SESSIONS switched-on sessions and MAXIMUM_OPEN_PROMPTS open
prompts, past which a new one is refused rather than an old one dropped; a batch of questions
that would pass the cap is refused whole. A session switched off takes its prompts with it.
Session numbers and prompt numbers are separate, and neither is reused while the process lives
(BOARD is one per process), so a reply meant for a prompt that has since closed cannot land on
a later one (the design note's "Calls this draft made").

Each open prompt holds the gateway's own id for it and the gateway's own words, as the
listener read them from the session when the prompt opened; a reply answers that id and no
other. One event may open several prompts: each question of a batch request gets a number of
its own, bound to the request's id and the question's own id, and the event's one close takes
them all. The poster's text is never kept here.

The listener touches it from the gateway's event loop alone, so it holds no lock.
"""

from __future__ import annotations

import enum
import itertools
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol

MAXIMUM_OPEN_PROMPTS = 16
MAXIMUM_SESSIONS = 8


class GatewayCopy(Protocol):
    """One prompt as the listener read it from the session (`gateway_session_client.GatewayPrompt`).

    Its `approvable_by_text`, when it has one, is read with getattr: a copy without it is not
    approvable by text.
    """

    prompt_id: str
    text: str
    choices: tuple[str, ...]
    question_id: str
    multi_select: bool


class PromptKind(enum.Enum):
    """What an open prompt waits on: a command to approve, or a question to answer."""

    APPROVAL = "approval"
    QUESTION = "question"


class AnswerMode(enum.Enum):
    """What a text may answer a switched-on session's question with, as typed at the Mac.

    CHOICES (`/text on`, and a `session_on` that names no mode): only a choice's number,
    picked from the question's own choices. WORDS (`/text on words`): a choice's number, or
    words sent as typed. Only the event route sets it; nothing a text says changes it.
    """

    CHOICES = "choices"
    WORDS = "words"


class BoardRefusal(Exception):
    """An event the board will not apply; the message names no session, prompt or label."""


class BoardFullError(BoardRefusal):
    """A new session or prompt past the board's cap."""


class DuplicatePromptError(BoardRefusal):
    """A prompt already open under the same request id, or the gateway's prompt already numbered."""


class SessionNotOnError(BoardRefusal):
    """An event about a session that is not switched on."""


@dataclass(frozen=True)
class SwitchedOnSession:
    """One session switched on at the Mac: its list number, its id, its profile, its label, and its answer mode."""

    number: int
    session_id: str
    profile: str
    label: str
    answers: AnswerMode = AnswerMode.CHOICES


@dataclass(frozen=True)
class OpenPrompt:
    """One prompt a switched-on session waits on, under the number its text carries.

    *prompt_id* is the gateway's id for it, *text* the gateway's own words (an approval's
    command, a question's question) and *choices* a question's offered choices, all as the
    session's attach showed them; for a question of a batch request, *prompt_id* is the
    request's id and *question_id* the question's own id in it. *multi_select* says the
    question takes several choices at the Mac. *approvable_by_text* says an approval may be
    approved once by a text: its `choices` listed session when it was read (Zack's ruling of
    2026-12-08: a command Hermes's guard refused is approved only at the Mac). *request_id* is
    the poster's id, by which it closes.
    """

    number: int
    session_id: str
    request_id: str
    kind: PromptKind
    text: str
    prompt_id: str
    choices: tuple[str, ...] = ()
    question_id: str = ""
    multi_select: bool = False
    approvable_by_text: bool = False


class SessionBoard:
    """The switched-on sessions and their open prompts."""

    def __init__(self) -> None:
        self._prompt_numbers = itertools.count(1)
        self._prompts: dict[int, OpenPrompt] = {}
        self._session_numbers = itertools.count(1)
        self._sessions: dict[str, SwitchedOnSession] = {}

    def switch_on(self, session_id: str, profile: str, label: str,
                  answers: AnswerMode = AnswerMode.CHOICES) -> SwitchedOnSession:
        """Put a session on the board, or take a new profile, label and answer mode for one already on.

        One already on keeps its number and its open prompts: `/text on` typed again at the
        Mac narrows or widens what a text may answer them with.

        Raises:
            BoardFullError: a new session while MAXIMUM_SESSIONS are on.
        """
        known = self._sessions.get(session_id)
        if known is not None:
            updated = replace(known, label=label, profile=profile, answers=answers)
        elif len(self._sessions) >= MAXIMUM_SESSIONS:
            raise BoardFullError(f"the board already holds {MAXIMUM_SESSIONS} sessions")
        else:
            updated = SwitchedOnSession(number=next(self._session_numbers), session_id=session_id,
                                        profile=profile, label=label, answers=answers)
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

    def check_can_open(self, session_id: str, request_id: str) -> SwitchedOnSession:
        """The session, unless `open_prompt` would refuse a prompt under *request_id*: checked before the gateway is read.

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
        return self._sessions[session_id]

    def open_prompt(self, session_id: str, request_id: str, kind: PromptKind, text: str, *, prompt_id: str,
                    choices: tuple[str, ...] = (), approvable_by_text: bool = False) -> OpenPrompt:
        """Open the gateway's prompt *prompt_id* for a switched-on session under the next prompt number.

        Raises:
            as `open_prompts`.
        """
        copy = _Copy(prompt_id=prompt_id, text=text, choices=choices, approvable_by_text=approvable_by_text)
        return self.open_prompts(session_id, request_id, kind, (copy,))[0]

    def open_prompts(self, session_id: str, request_id: str, kind: PromptKind,
                     copies: Sequence[GatewayCopy]) -> tuple[OpenPrompt, ...]:
        """Open each of *copies*, read from the session for one event, under the next prompt numbers in order.

        All or none: past the cap, or with any of them numbered already, none is opened.

        Raises:
            SessionNotOnError: the session is not on the board.
            DuplicatePromptError: the session already has a prompt open under *request_id*, or
                has one of the gateway's ids numbered already.
            BoardFullError: opening them all would pass MAXIMUM_OPEN_PROMPTS.
        """
        self.check_can_open(session_id, request_id)
        numbered = self.numbered_prompt_ids(session_id)
        if any(copy.prompt_id in numbered for copy in copies):
            raise DuplicatePromptError("that prompt is already open")
        if len(self._prompts) + len(copies) > MAXIMUM_OPEN_PROMPTS:
            raise BoardFullError(f"the board would hold more than {MAXIMUM_OPEN_PROMPTS} open prompts")
        opened = tuple(OpenPrompt(number=next(self._prompt_numbers), session_id=session_id, request_id=request_id,
                                  kind=kind, text=copy.text, prompt_id=copy.prompt_id, choices=copy.choices,
                                  question_id=copy.question_id, multi_select=copy.multi_select,
                                  approvable_by_text=getattr(copy, "approvable_by_text", False) is True)
                       for copy in copies)
        for prompt in opened:
            self._prompts[prompt.number] = prompt
        return opened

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

    def numbered_prompt_ids(self, session_id: str) -> frozenset[str]:
        """The gateway's ids of a session's open prompts that already carry a number."""
        return frozenset(prompt.prompt_id for prompt in self.prompts_of(session_id))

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


@dataclass(frozen=True)
class _Copy:
    """A prompt read alone, for `open_prompt`."""

    prompt_id: str
    text: str
    choices: tuple[str, ...] = ()
    question_id: str = ""
    multi_select: bool = False
    approvable_by_text: bool = False


# One per process, so no number is reused while it lives: the listener reads it through the module.
BOARD = SessionBoard()
