"""A session command, from its text to the line texted back (the design note's parts 4 and 5).

The listener hands over a text whose first token is `/s` once every check on the text has
passed, and the text never reaches the gateway as a turn. This reads the board, never changes
it, and asks the gateway client for at most one action: answer a question (or lock one
question of a batch), approve once or deny an approval, or stop a session. Every outcome is
one line from `session_text`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from . import session_grammar, session_text
from .gateway_session_client import (
    ActionResult,
    AnswerApproval,
    AnswerQuestion,
    LockAnswer,
    Outcome,
    SessionAction,
    SessionTarget,
    StopTurn,
)
from .session_board import PromptKind, SessionBoard

YES = "yes"

Act = Callable[[SessionTarget, SessionAction], ActionResult]


@dataclass(frozen=True)
class SessionReply:
    """The line to text back, and one word for the log that holds nothing of the text."""

    text: str
    outcome: str


async def answer_session_text(text: str, board: SessionBoard, act: Act) -> SessionReply:
    """Carry out the session command *text* and return the line to text back.

    Args:
        text: a text whose first token is `/s` (`session_grammar.is_session_command`).
        board: the switched-on sessions and open prompts, read and never changed here.
        act: the gateway client's blocking entry point, run off the event loop.
    """
    command = session_grammar.parse_session_command(text)
    if isinstance(command, session_grammar.ListSessions):
        listed = [(session, board.prompts_of(session.session_id)) for session in board.sessions()]
        return SessionReply(session_text.compose_session_list(listed), "listed")
    if isinstance(command, session_grammar.StopSession):
        return await stop_session(command, board, act)
    if isinstance(command, session_grammar.PromptReply):
        return await reply_to_prompt(command, board, act)
    return SessionReply(session_text.HELP_TEXT, "help")


async def stop_session(command: session_grammar.StopSession, board: SessionBoard, act: Act) -> SessionReply:
    """Stop session *command.number* of the list, when it is on the list."""
    session = board.session(command.number)
    if session is None:
        return SessionReply(session_text.SESSION_NOT_LISTED_TEXT, "not_listed")
    target = SessionTarget(profile=session.profile, session_id=session.session_id)
    result = await asyncio.to_thread(act, target, StopTurn())
    return reply_for(result, SessionReply(session_text.STOPPED_TEXT, "stopped"))


async def reply_to_prompt(command: session_grammar.PromptReply, board: SessionBoard, act: Act) -> SessionReply:
    """Answer, approve or deny prompt *command.number*, as its kind allows.

    The action names the gateway's id the board recorded for that number, so it can settle
    only the prompt whose words were texted: a question of a batch request is locked by its
    request's id and its own question id, any other question answered by its prompt id.
    """
    prompt = board.prompt(command.number)
    session = board.session_for(prompt.session_id) if prompt is not None else None
    if prompt is None or session is None:
        return SessionReply(session_text.PROMPT_NOT_OPEN_TEXT, "not_open")
    action: SessionAction
    if prompt.kind is PromptKind.APPROVAL:
        if command.verdict is None:
            return SessionReply(session_text.REPLY_DOES_NOT_FIT_TEXT, "does_not_fit")
        action = AnswerApproval(prompt_id=prompt.prompt_id, approve=command.verdict == YES)
        done = (SessionReply(session_text.APPROVED_TEXT, "approved") if action.approve
                else SessionReply(session_text.DENIED_TEXT, "denied"))
    else:
        action = (LockAnswer(request_id=prompt.prompt_id, question_id=prompt.question_id, words=command.words)
                  if prompt.question_id else AnswerQuestion(prompt_id=prompt.prompt_id, words=command.words))
        done = SessionReply(session_text.ANSWERED_TEXT, "answered")
    target = SessionTarget(profile=session.profile, session_id=session.session_id)
    return reply_for(await asyncio.to_thread(act, target, action), done)


def reply_for(result: ActionResult, done: SessionReply) -> SessionReply:
    """The line for the gateway's outcome: *done*, not open, or the gateway's failure."""
    if result.outcome is Outcome.DONE:
        return done
    if result.outcome is Outcome.NOT_OPEN:
        return SessionReply(session_text.PROMPT_NOT_OPEN_TEXT, "not_open")
    return SessionReply(session_text.GATEWAY_FAILED_TEXT, f"failed: {result.reason}")
