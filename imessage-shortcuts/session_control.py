"""A session command, from its text to the line texted back (the design note's parts 4 and 5).

The listener hands over a text whose first token is `/s` once every check on the text has
passed, and the text never reaches the gateway as a turn. Then, in this order (the 2026-12-09
design note, "The order, and what each stage is"):

1. sanitize: the text loses its hidden characters (`session_sanitize`) before the grammar
   reads it, and a words answer longer than the cap is refused whole;
2. act: at most one action, through the gateway client: pick a question's choice or answer
   it (or lock one question of a batch), approve once or deny an approval, or stop a session;
3. confirm: what Hermes and the session confirm of it (`session_confirm`), with its retries;
4. compose: one line from `session_text`, built from that confirmation and never from the
   intent: a done line only from a `Confirmed`.

The listener sends the line, once. This reads the board and never changes it. A prompt, or a
session being stopped, is acted on by one text at a time: a second text for it while the
first is still out is refused (`IN_FLIGHT`).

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

from dataclasses import dataclass

from . import session_confirm, session_grammar, session_sanitize, session_text
from .gateway_session_client import (
    AnswerApproval,
    AnswerQuestion,
    LockAnswer,
    LockChoice,
    PickChoice,
    SessionAction,
    SessionTarget,
)
from .session_board import AnswerMode, OpenPrompt, PromptKind, SessionBoard, SwitchedOnSession
from .session_confirm import Saved, SessionCalls, Settled, Timing
from .session_reports import PromptReports

YES = "yes"
PROMPT_KEY = "prompt"
SESSION_KEY = "session"
# The prompts and the sessions whose action is still out, by board number. The listener runs
# every session command on the gateway's event loop, so a set with no lock is enough.
IN_FLIGHT: set[tuple[str, int]] = set()


@dataclass(frozen=True)
class SessionReply:
    """The line to text back, and one word for the log that holds nothing of the text."""

    text: str
    outcome: str


async def answer_session_text(text: str, board: SessionBoard, calls: SessionCalls, reports: PromptReports, *,
                              timing: Timing | None = None) -> SessionReply:
    """Carry out the session command *text* and return the line to text back.

    Args:
        text: a text whose first token is `/s` (`session_grammar.is_session_command`).
        board: the switched-on sessions and open prompts, read and never changed here.
        calls: the gateway client's blocking act and look, each run off the event loop.
        reports: the sessions' reports of how their waits ended.
        timing: the bounded waits; `session_confirm.TIMING` when None.
    """
    sanitized = session_sanitize.sanitize_session_text(text)
    if not session_grammar.is_session_command(sanitized):
        return SessionReply(session_text.HELP_TEXT, "help")
    command = session_grammar.parse_session_command(sanitized)
    if isinstance(command, session_grammar.ListSessions):
        listed = [(session, board.prompts_of(session.session_id)) for session in board.sessions()]
        return SessionReply(session_text.compose_session_list(listed), "listed")
    if isinstance(command, session_grammar.StopSession):
        return await stop_session(command, board, calls, timing)
    if isinstance(command, session_grammar.PromptReply):
        return await reply_to_prompt(command, board, calls, reports, timing)
    return SessionReply(session_text.HELP_TEXT, "help")


async def stop_session(command: session_grammar.StopSession, board: SessionBoard, calls: SessionCalls,
                       timing: Timing | None) -> SessionReply:
    """Stop session *command.number* of the list, when it is on the list and not being stopped already."""
    session = board.session(command.number)
    if session is None:
        return SessionReply(session_text.SESSION_NOT_LISTED_TEXT, "not_listed")
    key = (SESSION_KEY, session.number)
    if key in IN_FLIGHT:
        return SessionReply(session_text.STOP_IN_FLIGHT_TEXT, "in_flight")
    IN_FLIGHT.add(key)
    try:
        target = SessionTarget(profile=session.profile, session_id=session.session_id)
        settled = await session_confirm.settle_stop(target, calls, timing)
    finally:
        IN_FLIGHT.discard(key)
    return SessionReply(session_text.compose_settled(settled, command.number), session_text.settled_word(settled))


async def reply_to_prompt(command: session_grammar.PromptReply, board: SessionBoard, calls: SessionCalls,
                          reports: PromptReports, timing: Timing | None) -> SessionReply:
    """Answer, approve or deny prompt *command.number*, as its kind and its session's mode allow.

    The action names the gateway's id the board recorded for that number, so it can settle
    only the prompt whose words were texted: a question of a batch request is locked by its
    request's id and its own question id, any other question answered by its prompt id.
    """
    prompt = board.prompt(command.number)
    session = board.session_for(prompt.session_id) if prompt is not None else None
    if prompt is None or session is None:
        return SessionReply(session_text.PROMPT_NOT_OPEN_TEXT, "not_open")
    action = prompt_action(command, prompt, session)
    if isinstance(action, SessionReply):
        return action
    key = (PROMPT_KEY, prompt.number)
    if key in IN_FLIGHT:
        return SessionReply(session_text.PROMPT_IN_FLIGHT_TEXT, "in_flight")
    IN_FLIGHT.add(key)
    try:
        target = SessionTarget(profile=session.profile, session_id=session.session_id)
        settled = await session_confirm.settle_answer(target, action, prompt, calls, reports, timing)
    finally:
        IN_FLIGHT.discard(key)
    return SessionReply(session_text.compose_settled(settled, prompt.number, waiting_numbers(board, prompt, settled)),
                        session_text.settled_word(settled))


def prompt_action(command: session_grammar.PromptReply, prompt: OpenPrompt,
                  session: SwitchedOnSession) -> SessionAction | SessionReply:
    """The action *command* asks of *prompt*, or the fixed line when nothing may be sent."""
    if prompt.kind is not PromptKind.APPROVAL:
        return question_action(command, prompt, session)
    if command.verdict is None:
        return SessionReply(session_text.REPLY_DOES_NOT_FIT_TEXT, "does_not_fit")
    if command.verdict == YES and not prompt.approvable_by_text:
        # Hermes offered it only as one run, as for a command its guard refused: the Mac's to approve.
        return SessionReply(session_text.APPROVE_AT_THE_MAC_TEXT, "at_the_mac")
    return AnswerApproval(prompt_id=prompt.prompt_id, approve=command.verdict == YES)


def question_action(command: session_grammar.PromptReply, prompt: OpenPrompt,
                    session: SwitchedOnSession) -> SessionAction | SessionReply:
    """The action that answers question *prompt* with *command*, or the fixed line when nothing may be sent.

    A bare whole number on a question that offered choices picks one, in either mode, and
    the action carries the number and the count texted, never a string. Anything else is
    words, sent as typed only in a session switched on with words, and only up to the cap.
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
    if len(command.words) > session_sanitize.MAXIMUM_ANSWER_CHARACTERS:
        # Refused whole: a cut answer would send words that were not typed.
        return SessionReply(session_text.ANSWER_TOO_LONG_TEXT, "too_long")
    if prompt.question_id:
        return LockAnswer(request_id=prompt.prompt_id, question_id=prompt.question_id, words=command.words)
    return AnswerQuestion(prompt_id=prompt.prompt_id, words=command.words)


def waiting_numbers(board: SessionBoard, prompt: OpenPrompt, settled: Settled) -> tuple[int, ...]:
    """The board's numbers of the batch questions a saved answer leaves waiting, as Hermes's lock named them."""
    if not isinstance(settled, Saved):
        return ()
    return tuple(other.number for other in board.prompts_of(prompt.session_id)
                 if other.prompt_id == prompt.prompt_id and other.question_id in settled.waiting)
