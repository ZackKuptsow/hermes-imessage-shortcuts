"""The act and confirm stages of a session command: what its one action did, as Hermes and the session confirm it.

Zack's rulings of 2026-12-09 (the design note
`docs/superpowers/specs/2026-12-09-session-replies-after-confirmation-design.md`): a reply
comes only after the action, and says it happened only when the session confirmed it. So a
line that says an action happened needs both Hermes's own answer to the call that it took it
(`resolved` for an approval or a pending question, `ok` for the lock that completes a batch,
an interrupt it took for a stop) and a look at the session afterwards that agrees:

- for an approval or a question, the session's own report of how the wait ended
  (`session_reports`: Hermes's `on_human_input_resolved` outcome, posted with `prompt_closed`),
  waited for a bounded while; when it has not come, a fresh attach that no longer lists the
  prompt (the note's "Calls this draft made", 2);
- for one question of a batch that leaves others waiting, the fresh attach the client made
  right after the lock, showing the answer saved: that is `Saved`, never done;
- for a stop, a later attach showing the turn no longer running, which the client polls for.

Only `settle_answer` and `settle_stop` make a `Confirmed`, and `session_text` composes a done
line from a `Confirmed` alone. Every other ending is a status line that claims nothing ran.

Retries, each bounded. A failure before any action call went out is retried, the whole
attempt, ATTEMPTS times in all, after ATTEMPT_PAUSES. A failure after the call went out
leaves the state unknown: a fresh look comes first, and an answer still open under the same
id is sent once more (Hermes binds an answer to the prompt's id and answers
`already_resolved` when the first landed, so it cannot land twice); a stop is sent once more
only to the same generation and turn. Anything else is settled by the session's report, if it
came, and otherwise reported as not confirmed.
"""

from __future__ import annotations

import asyncio
import enum
from collections.abc import Callable
from dataclasses import dataclass

from .gateway_session_client import (
    NO_EXECUTION_GENERATION,
    NO_RUNNING_STATE,
    ActionResult,
    AnswerApproval,
    LockAnswer,
    LockChoice,
    Outcome,
    PickChoice,
    SessionAction,
    SessionLook,
    SessionTarget,
    StopTurn,
)
from .session_board import OpenPrompt
from .session_reports import PromptReports

# A failure before any action call went out is tried again after each pause: three attempts in all.
ATTEMPT_PAUSES = (0.5, 1.0)
ATTEMPTS = 1 + len(ATTEMPT_PAUSES)
# How long a reply waits for the session's report of how the wait ended, and how often it looks.
REPORT_WAIT_SECONDS = 5.0
REPORT_POLL_SECONDS = 0.05
# The outcome Hermes reports for the action that was sent (`tools/approval_gateway_wait.py`,
# `_hook_choice`: the approval's choice; the clarify callbacks' `submitted`).
APPROVED_OUTCOME = "once"
DENIED_OUTCOME = "deny"
SUBMITTED_OUTCOME = "submitted"
# A stop's failures in which the gateway was reached and its attach did not say what the session
# runs: nothing was sent, and the reply must not say the gateway could not be reached.
STATE_NOT_READ_REASONS = frozenset({NO_EXECUTION_GENERATION, NO_RUNNING_STATE})


@dataclass(frozen=True)
class Timing:
    """The bounded waits a session command takes; tests pass their own."""

    attempt_pauses: tuple[float, ...] = ATTEMPT_PAUSES
    report_wait_seconds: float = REPORT_WAIT_SECONDS
    report_poll_seconds: float = REPORT_POLL_SECONDS


TIMING = Timing()


@dataclass(frozen=True)
class SessionCalls:
    """The gateway client's two blocking entry points, run off the event loop."""

    act: Callable[[SessionTarget, SessionAction], ActionResult]
    look: Callable[[SessionTarget], SessionLook]


class DoneKind(enum.Enum):
    """What a confirmed action did."""

    ANSWERED = "answered"
    APPROVED = "approved"
    DENIED = "denied"
    STOPPED = "stopped"


class SentKind(enum.Enum):
    """What went out, for a line that says it was sent and not confirmed."""

    ANSWER = "answer"
    APPROVE = "approve"
    DENY = "deny"
    PICK = "pick"
    STOP = "stop"


class NothingDoneReason(enum.Enum):
    """Why nothing was done, each confirmed: nothing sent, or Hermes's own answer that it took nothing."""

    AT_THE_MAC = "at_the_mac"
    NOT_OPEN = "not_open"
    NOTHING_TO_STOP = "nothing_to_stop"
    STATE_NOT_READ = "state_not_read"  # the gateway answered the attach, which did not say what the session runs
    STOP_NOT_TAKEN = "stop_not_taken"
    UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class Confirmed:
    """Hermes took the action and a look at the session agreed. Made here alone."""

    done: DoneKind
    retried: bool = False


@dataclass(frozen=True)
class Saved:
    """One question of a batch: Hermes took the lock and a fresh attach showed the answer saved.

    *waiting* holds the question ids the session still waits on, as Hermes's lock named them.
    """

    waiting: tuple[str, ...]
    retried: bool = False


@dataclass(frozen=True)
class EndedAnotherWay:
    """The session reported the wait ended with *outcome*, not the one sent."""

    outcome: str


@dataclass(frozen=True)
class NotConfirmed:
    """*sent* went out, and nothing afterwards agreed it landed."""

    sent: SentKind
    retried: bool = False


@dataclass(frozen=True)
class NothingDone:
    """Nothing was done, and that is confirmed; *detail* is a failure's bounded word."""

    reason: NothingDoneReason
    detail: str = ""


Settled = Confirmed | Saved | EndedAnotherWay | NotConfirmed | NothingDone


@dataclass(frozen=True)
class ActionMeaning:
    """For one action: the done line it may earn, what to call it unconfirmed, and the outcome it reports as."""

    done: DoneKind
    sent: SentKind
    expected_outcome: str


def meaning_of(action: SessionAction) -> ActionMeaning:
    """What *action* earns when confirmed, what it is called when not, and the session's outcome for it."""
    if isinstance(action, AnswerApproval):
        if action.approve:
            return ActionMeaning(DoneKind.APPROVED, SentKind.APPROVE, APPROVED_OUTCOME)
        return ActionMeaning(DoneKind.DENIED, SentKind.DENY, DENIED_OUTCOME)
    sent = SentKind.PICK if isinstance(action, (PickChoice, LockChoice)) else SentKind.ANSWER
    return ActionMeaning(DoneKind.ANSWERED, sent, SUBMITTED_OUTCOME)


def current_timing(timing: Timing | None) -> Timing:
    """*timing*, or the module's TIMING read now (a default argument would bind it at import)."""
    return timing if timing is not None else TIMING


async def attempt(calls: SessionCalls, target: SessionTarget, action: SessionAction,
                  timing: Timing) -> tuple[ActionResult, int]:
    """Act, retrying the whole attempt after each pause while no action call went out; the result and attempts made."""
    result = await asyncio.to_thread(calls.act, target, action)
    attempts = 1
    for pause in timing.attempt_pauses:
        if result.outcome is not Outcome.FAILED:
            break
        await asyncio.sleep(pause)
        result = await asyncio.to_thread(calls.act, target, action)
        attempts += 1
    return result, attempts


def nothing_sent(result: ActionResult) -> NothingDone | None:
    """The confirmed ending of an action whose call never went out, or None when it went out."""
    if result.outcome is Outcome.FAILED:
        if result.reason in STATE_NOT_READ_REASONS:
            return NothingDone(NothingDoneReason.STATE_NOT_READ, result.reason)
        return NothingDone(NothingDoneReason.UNREACHABLE, result.reason)
    if result.outcome is Outcome.NOT_OPEN:
        return NothingDone(NothingDoneReason.NOT_OPEN)
    if result.outcome is Outcome.AT_THE_MAC:
        return NothingDone(NothingDoneReason.AT_THE_MAC)
    if result.outcome is Outcome.NOTHING_TO_STOP:
        return NothingDone(NothingDoneReason.NOTHING_TO_STOP)
    return None


async def settle_answer(target: SessionTarget, action: SessionAction, prompt: OpenPrompt, calls: SessionCalls,
                        reports: PromptReports, timing: Timing | None = None) -> Settled:
    """Answer, approve or deny *prompt* with *action*, and say what was confirmed of it.

    Args:
        target: the session and the profile whose gateway holds it.
        action: the one action, never a stop.
        prompt: the board's prompt the action answers: its gateway id for the look, and its
            session and poster's request id for the report.
        calls: the gateway client's act and look.
        reports: the sessions' reports of how their waits ended.
        timing: the bounded waits; the module's TIMING when None.
    """
    timing = current_timing(timing)
    meaning = meaning_of(action)
    result, attempts = await attempt(calls, target, action, timing)
    ended_before_sending = nothing_sent(result)
    if ended_before_sending is not None:
        return ended_before_sending
    sent_twice = False
    if result.outcome is Outcome.UNKNOWN:
        look = await asyncio.to_thread(calls.look, target)
        if look.reached and prompt.prompt_id in look.open_ids:
            # Still open under the same id: the same answer once more, which Hermes binds to that id.
            result = await asyncio.to_thread(calls.act, target, action)
            sent_twice = result.call_went_out
    retried = attempts > 1 or sent_twice
    if result.outcome is Outcome.TAKEN:
        if isinstance(action, (LockAnswer, LockChoice)) and result.remaining:
            return Saved(result.remaining, retried) if result.saved else NotConfirmed(meaning.sent, sent_twice)
        return await confirm_taken(target, prompt, meaning, (retried, sent_twice), calls, reports, timing)
    report = await reports.wait_for(prompt.session_id, prompt.request_id, seconds=timing.report_wait_seconds,
                                    poll_seconds=timing.report_poll_seconds)
    if report is not None and report != meaning.expected_outcome:
        return EndedAnotherWay(report)
    if result.outcome is Outcome.REFUSED and not sent_twice:
        return NothingDone(NothingDoneReason.NOT_OPEN)  # Hermes's own word: the answer did not land
    return NotConfirmed(meaning.sent, sent_twice)


async def confirm_taken(target: SessionTarget, prompt: OpenPrompt, meaning: ActionMeaning,
                        retries: tuple[bool, bool], calls: SessionCalls, reports: PromptReports,
                        timing: Timing) -> Settled:
    """Hermes took the answer: the session's report, or a fresh attach that no longer lists the prompt, must agree.

    *retries* says whether the action was retried at all, and whether its call went out twice.
    """
    retried, sent_twice = retries
    report = await reports.wait_for(prompt.session_id, prompt.request_id, seconds=timing.report_wait_seconds,
                                    poll_seconds=timing.report_poll_seconds)
    if report == meaning.expected_outcome:
        return Confirmed(meaning.done, retried)
    if report is not None:
        return EndedAnotherWay(report)
    look = await asyncio.to_thread(calls.look, target)
    if look.reached and prompt.prompt_id not in look.open_ids:
        return Confirmed(meaning.done, retried)
    return NotConfirmed(meaning.sent, sent_twice)


async def settle_stop(target: SessionTarget, calls: SessionCalls, timing: Timing | None = None) -> Settled:
    """Stop *target*'s running turn, and say what was confirmed of it.

    The client sends no interrupt to a session with no running turn, reads Hermes's answer to
    the interrupt, and polls for the turn to end (`gateway_session_client`). A stop whose
    answer was lost is sent once more only when a fresh look shows the same generation and
    the same turn still running, and the client checks that again on its own attach.
    """
    timing = current_timing(timing)
    result, attempts = await attempt(calls, target, StopTurn(), timing)
    ended_before_sending = nothing_sent(result)
    if ended_before_sending is not None:
        return ended_before_sending
    if result.outcome is Outcome.REFUSED:
        return NothingDone(NothingDoneReason.STOP_NOT_TAKEN)
    sent_twice = False
    if result.outcome is Outcome.UNKNOWN:
        look = await asyncio.to_thread(calls.look, target)
        if (look.reached and look.running is True and look.generation == result.generation
                and look.turn == result.turn):
            result = await asyncio.to_thread(calls.act, target,
                                             StopTurn(generation=result.generation, turn=result.turn))
            sent_twice = result.call_went_out
    retried = attempts > 1 or sent_twice
    if result.outcome is Outcome.TAKEN and result.ended:
        return Confirmed(DoneKind.STOPPED, retried)
    return NotConfirmed(SentKind.STOP, sent_twice)
