"""The texts session control sends to the owner's phone, composed here and nowhere else.

A switched-on session's prompt goes out as its number, the session's label, the question or
the command, and the reply that answers it. `/s` gets the list, and every other outcome one
fixed line. Plain text, with no Markdown: Messages shows it as literal characters.
"""

from __future__ import annotations

from collections.abc import Iterable

from .session_board import OpenPrompt, PromptKind, SwitchedOnSession

ANSWERED_TEXT = "Done: answered."
APPROVED_TEXT = "Done: approved once."
DENIED_TEXT = "Done: denied."
GATEWAY_FAILED_TEXT = "The gateway at the Mac could not be reached or refused, so nothing was done."
HELP_TEXT = ("Session commands: /s lists them. /s 4 yes or /s 4 no answers approval 4. "
             "/s 3 and your words answers question 3. /s stop 2 stops session 2.")
NO_SESSIONS_TEXT = "No session is switched on for texts."
PROMPT_NOT_OPEN_TEXT = "That prompt is not open, so nothing was sent."
REPLY_DOES_NOT_FIT_TEXT = "An approval takes yes or no, so nothing was sent."
SESSION_NOT_LISTED_TEXT = "That session is not on the list, so nothing was stopped."
STOPPED_TEXT = "Done: stopped."

UNLABELLED = "a session"
NOTHING_WAITING = "nothing waiting"


def one_line_label(label: str) -> str:
    """A session's label on one line, or UNLABELLED when it is blank."""
    return " ".join(label.split()) or UNLABELLED


def compose_prompt_text(prompt: OpenPrompt, label: str) -> str:
    """The text for one open prompt of the session labelled *label*.

    The question or command is the gateway's own, read from the session when the prompt
    opened, trimmed and otherwise kept as the gateway holds it: a command to approve must read
    as the session will run it. A question's offered choices follow it, one to a line.
    """
    lead = f"{prompt.kind.value.capitalize()} {prompt.number} from {one_line_label(label)}:"
    body = prompt.text.strip()
    if prompt.kind is PromptKind.APPROVAL:
        reply = f"To run it once: /s {prompt.number} yes\nTo deny it: /s {prompt.number} no"
    else:
        reply = f"To answer: /s {prompt.number} your answer"
        if prompt.choices:
            body += "\nChoices:" + "".join(f"\n- {' '.join(choice.split())}" for choice in prompt.choices)
    return f"{lead}\n{body}\n\n{reply}"


def compose_session_list(listed: Iterable[tuple[SwitchedOnSession, tuple[OpenPrompt, ...]]]) -> str:
    """`/s`'s answer: one line per switched-on session and what it waits on, or NO_SESSIONS_TEXT."""
    lines = []
    for session, prompts in listed:
        waiting = ", ".join(f"{prompt.kind.value} {prompt.number}" for prompt in prompts) or NOTHING_WAITING
        lines.append(f"Session {session.number}, {one_line_label(session.label)}: {waiting}")
    return "\n".join(lines) or NO_SESSIONS_TEXT
