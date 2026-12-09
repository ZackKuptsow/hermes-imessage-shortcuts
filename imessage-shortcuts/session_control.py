"""A session command, from its text to the line texted back (the design note's parts 4 and 5).

The listener hands over a text whose first token is `/s` once every check on the text has
passed, and the text never reaches the gateway as a turn. This reads the board, never changes
it, and asks the gateway client for at most one action: pick a question's choice or answer it
(or lock one question of a batch), approve once or deny an approval, or stop a session. Every
outcome is one line from `session_text`.

What a question takes is the session's answer mode, typed at the Mac. In both modes a bare
whole number from 1 to the number of choices the question offered picks that choice: the
action carries the number, and the gateway client takes the choice's own string from a fresh
attach, so no string a text carried is sent. In a session switched on with `/text on`
(choices only) anything else is refused before the gateway is reached, and a question that
offered no choices waits at the Mac. Only a session switched on with `/text on words` sends
other words, as typed.

An approval is approved by text only when its read found Hermes would let a person approve it
beyond one run (`OpenPrompt.approvable_by_text`); otherwise, as for a command Hermes's guard
refused, `/s N yes` reaches nothing, not even an attach, and only `/s N no` is sent.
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
    LockChoice,
    Outcome,
    PickChoice,
    SessionAction,
    SessionTarget,
    StopTurn,
)
from .session_board import AnswerMode, OpenPrompt, PromptKind, SessionBoard, SwitchedOnSession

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
    """Answer, approve or deny prompt *command.number*, as its kind and its session's mode allow.

    The action names the gateway's id the board recorded for that number, so it can settle
    only the prompt whose words were texted: a question of a batch request is locked by its
    request's id and its own question id, any other question answered by its prompt id.
    """
    prompt = board.prompt(command.number)
    session = board.session_for(prompt.session_id) if prompt is not None else None
    if prompt is None or session is None:
        return SessionReply(session_text.PROMPT_NOT_OPEN_TEXT, "not_open")
    action: SessionAction | SessionReply
    if prompt.kind is PromptKind.APPROVAL:
        if command.verdict is None:
            return SessionReply(session_text.REPLY_DOES_NOT_FIT_TEXT, "does_not_fit")
        if command.verdict == YES and not prompt.approvable_by_text:
            # Hermes offered it only as one run, as for a command its guard refused: the Mac's to approve.
            return SessionReply(session_text.APPROVE_AT_THE_MAC_TEXT, "at_the_mac")
        action = AnswerApproval(prompt_id=prompt.prompt_id, approve=command.verdict == YES)
        done = (SessionReply(session_text.APPROVED_TEXT, "approved") if action.approve
                else SessionReply(session_text.DENIED_TEXT, "denied"))
    else:
        action = question_action(command, prompt, session)
        if isinstance(action, SessionReply):
            return action
        done = SessionReply(session_text.ANSWERED_TEXT, "answered")
    target = SessionTarget(profile=session.profile, session_id=session.session_id)
    return reply_for(await asyncio.to_thread(act, target, action), done)


def question_action(command: session_grammar.PromptReply, prompt: OpenPrompt,
                    session: SwitchedOnSession) -> SessionAction | SessionReply:
    """The action that answers question *prompt* with *command*, or the fixed line when nothing may be sent.

    A bare whole number on a question that offered choices picks one, in either mode, and
    the action carries the number and the count texted, never a string. Anything else is
    words, sent as typed only in a session switched on with words.
    """
    choice = command.choice
    if prompt.choices and choice is not None:
        if not 1 <= choice <= len(prompt.choices):
            return SessionReply(session_text.NO_SUCH_CHOICE_TEXT, "no_such_choice")
        if prompt.question_id:
            return LockChoice(request_id=prompt.prompt_id, question_id=prompt.question_id, choice=choice,
                              choice_count=len(prompt.choices))
        return PickChoice(prompt_id=prompt.prompt_id, choice=choice, choice_count=len(prompt.choices))
    if session.answers is not AnswerMode.WORDS:
        if not prompt.choices:
            return SessionReply(session_text.WAITS_AT_THE_MAC_TEXT, "waits_at_the_mac")
        return SessionReply(session_text.CHOICES_ONLY_TEXT, "choices_only")
    if prompt.question_id:
        return LockAnswer(request_id=prompt.prompt_id, question_id=prompt.question_id, words=command.words)
    return AnswerQuestion(prompt_id=prompt.prompt_id, words=command.words)


def reply_for(result: ActionResult, done: SessionReply) -> SessionReply:
    """The line for the gateway's outcome: *done*, not open, approvable only at the Mac, or the gateway's failure."""
    if result.outcome is Outcome.DONE:
        return done
    if result.outcome is Outcome.NOT_OPEN:
        return SessionReply(session_text.PROMPT_NOT_OPEN_TEXT, "not_open")
    if result.outcome is Outcome.AT_THE_MAC:
        return SessionReply(session_text.APPROVE_AT_THE_MAC_TEXT, "at_the_mac")
    return SessionReply(session_text.GATEWAY_FAILED_TEXT, f"failed: {result.reason}")
