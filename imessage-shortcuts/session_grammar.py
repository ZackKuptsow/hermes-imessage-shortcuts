"""The closed grammar of a session command: a text whose first token is `/s`.

Matched by the listener before the gateway sees a text, so a session command never reaches
either model as a turn (the design note's part 4). The set is closed:

    /s                    list the switched-on sessions
    /s <n> yes            approve prompt n once      (an approval)
    /s <n> no             deny prompt n              (an approval)
    /s <n> <k>            pick choice k of prompt n  (a question that offered choices)
    /s <n> <words>        answer prompt n            (a question, in a session that takes words;
                                                      yes and no are words there)
    /s stop <k>           stop session k of the list

Case does not matter, surrounding whitespace is trimmed, and a phone's `.`, `!` or `?` may
follow `yes`, `no`, a choice's number or `stop <k>`. Anything else beginning `/s` is help. No
command switches a session on, opens a prompt or changes what a session takes: only the event
route does those, from what was typed at the Mac.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PREFIX = "/s"
STOP_WORD = "stop"
# A phone adds these after a short reply.
CLOSING_PUNCTUATION = r"[.!?]*"
# ASCII digits only (str.isdigit takes superscripts and full-width digits), and few of them.
NUMBER = r"[0-9]{1,6}"
NUMBER_PATTERN = re.compile(NUMBER)
STOP_NUMBER_PATTERN = re.compile(rf"({NUMBER}){CLOSING_PUNCTUATION}")
CHOICE_PATTERN = STOP_NUMBER_PATTERN
VERDICT_PATTERN = re.compile(rf"(yes|no){CLOSING_PUNCTUATION}", re.IGNORECASE)


@dataclass(frozen=True)
class ListSessions:
    """`/s`: the switched-on sessions and what each waits on."""


@dataclass(frozen=True)
class PromptReply:
    """`/s <n> <words>`: a reply to prompt *number*, its words as written.

    Whether it approves, denies, picks or answers depends on the prompt and its session,
    which only the board knows: an approval takes a verdict, a question a choice's number or,
    in a session that takes words, the words.
    """

    number: int
    words: str

    @property
    def verdict(self) -> str | None:
        """`yes` or `no` when the words are exactly one of them, else None."""
        matched = VERDICT_PATTERN.fullmatch(self.words)
        return matched.group(1).lower() if matched else None

    @property
    def choice(self) -> int | None:
        """The choice's number when the words are a bare whole number, else None.

        Whether that number is one of the question's choices is the board's to say.
        """
        matched = CHOICE_PATTERN.fullmatch(self.words)
        return int(matched.group(1)) if matched else None


@dataclass(frozen=True)
class StopSession:
    """`/s stop <k>`: stop session *number* of the list."""

    number: int


@dataclass(frozen=True)
class Help:
    """Anything else beginning `/s`: one fixed line of help."""


SessionCommand = ListSessions | PromptReply | StopSession | Help


def is_session_command(text: str) -> bool:
    """True when the first whitespace-separated token of *text* is `/s`, in any case."""
    tokens = text.split(maxsplit=1)
    return bool(tokens) and tokens[0].lower() == PREFIX


def parse_session_command(text: str) -> SessionCommand:
    """The command *text* asks for.

    Raises:
        ValueError: *text* is not a session command (`is_session_command`).
    """
    if not is_session_command(text):
        raise ValueError("the text is not a session command")
    parts = text.strip().split(maxsplit=2)
    if len(parts) == 1:
        return ListSessions()
    if len(parts) == 2:
        return Help()
    first, rest = parts[1], parts[2]
    if NUMBER_PATTERN.fullmatch(first):
        return PromptReply(number=int(first), words=rest.strip())
    stop_number = STOP_NUMBER_PATTERN.fullmatch(rest)
    if first.lower() == STOP_WORD and stop_number:
        return StopSession(number=int(stop_number.group(1)))
    return Help()
