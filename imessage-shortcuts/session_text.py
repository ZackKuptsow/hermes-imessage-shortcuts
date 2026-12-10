"""The texts session control sends to the owner's phone, composed here and nowhere else.

A switched-on session's prompt goes out as its number, the session's label, the question (its
choices numbered) or the command, and the reply that answers it, which names what the
session's answer mode allows; a batch of questions goes out as one text listing each under its
own number. `/s` gets the list, with each session's mode, and every other outcome one fixed
line. Plain text, with no Markdown: Messages shows it as literal characters.

A reply to an action states only what was confirmed (`session_confirm`): a done line is
composed from a `Confirmed` alone, and says what Hermes and the session confirmed and nothing
more. "Done: approved once." says Hermes took the approval, never that the command ran.
Every other ending has a line of its own: saved, not confirmed, ended another way, or one
saying nothing was done.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .session_board import AnswerMode, OpenPrompt, PromptKind, SwitchedOnSession
from .session_confirm import (
    Confirmed,
    DoneKind,
    EndedAnotherWay,
    NotConfirmed,
    NothingDoneReason,
    Saved,
    SentKind,
    Settled,
)

ANSWER_TOO_LONG_TEXT = "That answer is longer than 1,000 characters, so nothing was sent."
ANSWERED_AFTER_RETRY_TEXT = "Done after a retry: answered."
ANSWERED_TEXT = "Done: answered."
APPROVE_AT_THE_MAC_TEXT = "That command can be approved only at the Mac, so nothing was sent."
APPROVED_AFTER_RETRY_TEXT = "Done after a retry: approved once."
APPROVED_TEXT = "Done: approved once."
CHOICES_ONLY_TEXT = "That session takes only a choice's number, like /s 3 1, so nothing was sent."
DENIED_AFTER_RETRY_TEXT = "Done after a retry: denied."
DENIED_TEXT = "Done: denied."
ENDED_ANSWERED_TEXT = "That prompt was answered another way, so your reply did not settle it."
ENDED_CANCELLED_TEXT = "That prompt ended when its turn stopped, before your reply settled it."
ENDED_TIMED_OUT_TEXT = "That prompt timed out before your reply settled it."
ENDED_WITHOUT_ANSWER_TEXT = "That prompt ended without an answer, before your reply settled it."
GATEWAY_FAILED_TEXT = "The gateway at the Mac could not be reached after 3 tries, so nothing was sent."
HELP_TEXT = ("Session commands: /s lists them. /s 4 yes or /s 4 no answers approval 4. "
             "/s 3 1 picks choice 1 of question 3, and in a session that takes words, /s 3 and your words "
             "answers it. /s stop 2 stops session 2.")
NO_SESSIONS_TEXT = "No session is switched on for texts."
NO_SUCH_CHOICE_TEXT = "That question has no choice with that number, so nothing was sent."
NOTHING_TO_STOP_TEXT = "That session has no running turn, so nothing was stopped."
PROMPT_IN_FLIGHT_TEXT = "That prompt is already being answered, so nothing was sent."
PROMPT_NOT_OPEN_TEXT = "That prompt is not open, so nothing was sent."
REPLY_DOES_NOT_FIT_TEXT = "An approval takes yes or no, so nothing was sent."
SESSION_NOT_LISTED_TEXT = "That session is not on the list, so nothing was stopped."
STATE_NOT_READ_TEXT = "That session did not show whether a turn is running, so nothing was stopped."
STOP_IN_FLIGHT_TEXT = "That session is already being stopped, so nothing was sent."
STOP_NOT_TAKEN_TEXT = "That session did not take the stop, so nothing was stopped."
STOPPED_AFTER_RETRY_TEXT = "Done after a retry: stopped."
STOPPED_TEXT = "Done: stopped."
UNSURE_TEXT = ("Something went wrong handling that, so it may or may not have reached the session. "
               "Check the session at the Mac.")
WAITS_AT_THE_MAC_TEXT = ("That question offers no choices and its session takes no words, so it waits at the Mac "
                         "and nothing was sent.")
# One question of a batch whose answer a fresh attach showed saved, and what the session still waits on.
SAVED_TEMPLATE = "{lead}: your answer to question {number}. The session still waits on {waiting}."
# An action that went out with nothing afterwards agreeing it landed.
NOT_CONFIRMED_TEMPLATE = "{what} was sent{times}, but the session did not confirm it. Check the session at the Mac."

DONE_LINES = {DoneKind.ANSWERED: ANSWERED_TEXT, DoneKind.APPROVED: APPROVED_TEXT, DoneKind.DENIED: DENIED_TEXT,
              DoneKind.STOPPED: STOPPED_TEXT}
DONE_AFTER_RETRY_LINES = {DoneKind.ANSWERED: ANSWERED_AFTER_RETRY_TEXT, DoneKind.APPROVED: APPROVED_AFTER_RETRY_TEXT,
                          DoneKind.DENIED: DENIED_AFTER_RETRY_TEXT, DoneKind.STOPPED: STOPPED_AFTER_RETRY_TEXT}
# What went out, by the number its text named.
SENT_NAMES = {SentKind.ANSWER: "Your answer to question {number}", SentKind.APPROVE: "Approve once for approval {number}",
              SentKind.DENY: "Deny for approval {number}", SentKind.PICK: "Your pick for question {number}",
              SentKind.STOP: "A stop for session {number}"}
NOTHING_DONE_LINES = {NothingDoneReason.AT_THE_MAC: APPROVE_AT_THE_MAC_TEXT,
                      NothingDoneReason.NOT_OPEN: PROMPT_NOT_OPEN_TEXT,
                      NothingDoneReason.NOTHING_TO_STOP: NOTHING_TO_STOP_TEXT,
                      NothingDoneReason.STATE_NOT_READ: STATE_NOT_READ_TEXT,
                      NothingDoneReason.STOP_NOT_TAKEN: STOP_NOT_TAKEN_TEXT,
                      NothingDoneReason.UNREACHABLE: GATEWAY_FAILED_TEXT}
# The session's outcomes, grouped by the fixed words a reply chooses for an ending not the one sent
# (Hermes's vocabulary: docs/session-commands.md, "What each reply confirms").
ANSWERED_OUTCOMES = frozenset({"always", "deny", "once", "session", "submitted"})
CANCELLED_OUTCOMES = frozenset({"cancelled"})
TIMED_OUT_OUTCOMES = frozenset({"timed_out", "timeout"})
UNKNOWN_WAITING = "the rest of that batch"

UNLABELLED = "a session"
NOTHING_WAITING = "nothing waiting"
# How the list marks an approval a text cannot approve.
AT_THE_MAC_MARK = " (at the Mac)"
# What an approval Hermes offered only as one run says in place of its yes, before its no.
ONLY_AT_THE_MAC = ("Hermes allows this one only as a single run, as it does for a command its guard refused. "
                   "To run it, approve it at the Mac.")
# How the list names each answer mode.
MODE_NAMES = {AnswerMode.CHOICES: "choices only", AnswerMode.WORDS: "choices or words"}
WAITS_AT_THE_MAC = ("It offers no choices to pick, so it waits at the Mac. Typed in the session, /text on words would "
                    "let a text answer it in words.")


def one_line_label(label: str) -> str:
    """A session's label on one line, or UNLABELLED when it is blank."""
    return " ".join(label.split()) or UNLABELLED


def question_body(prompt: OpenPrompt) -> str:
    """A question as the gateway holds it, trimmed, with its offered choices after it, numbered from 1."""
    body = prompt.text.strip()
    return body + "".join(f"\n{number}. {' '.join(choice.split())}"
                          for number, choice in enumerate(prompt.choices, start=1))


def question_reply(prompt: OpenPrompt, answers: AnswerMode) -> str:
    """How question *prompt* is answered by text, in a session of mode *answers*.

    A question that offered choices takes a pick in either mode, and words too in a session
    that takes words; one that offered none takes words, or in a choices-only session waits at
    the Mac. A multi-select question says a text picks one choice.
    """
    words = f"/s {prompt.number} your answer"
    if not prompt.choices:
        return f"To answer: {words}" if answers is AnswerMode.WORDS else WAITS_AT_THE_MAC
    pick = "To pick one choice (more can be picked at the Mac)" if prompt.multi_select else "To pick a choice"
    reply = f"{pick}: /s {prompt.number} 1"
    return f"{reply}, or to answer in words: {words}" if answers is AnswerMode.WORDS else reply


def compose_prompt_text(prompt: OpenPrompt, label: str, answers: AnswerMode) -> str:
    """The text for one open prompt of the session labelled *label*, whose answer mode is *answers*.

    The question or command is the gateway's own, read from the session when the prompt
    opened, trimmed and otherwise kept as the gateway holds it: a command to approve must read
    as the session will run it. A question's offered choices follow it, numbered. An approval
    a text may not approve (Hermes offered it only as one run) says so and offers only its no.
    """
    lead = f"{prompt.kind.value.capitalize()} {prompt.number} from {one_line_label(label)}:"
    if prompt.kind is PromptKind.APPROVAL:
        body = prompt.text.strip()
        approve = f"To run it once: /s {prompt.number} yes" if prompt.approvable_by_text else ONLY_AT_THE_MAC
        reply = f"{approve}\nTo deny it: /s {prompt.number} no"
    else:
        body = question_body(prompt)
        reply = question_reply(prompt, answers)
    return f"{lead}\n{body}\n\n{reply}"


def compose_prompts_text(prompts: Sequence[OpenPrompt], label: str, answers: AnswerMode) -> str:
    """The one text for what one event opened: a prompt alone as `compose_prompt_text`, or a batch of questions.

    A batch lists each question under its own number, with its choices and how a text
    answers it, and says that each needs its own reply.
    """
    if len(prompts) == 1:
        return compose_prompt_text(prompts[0], label, answers)
    lead = f"{len(prompts)} questions from {one_line_label(label)}:"
    blocks = [f"Question {prompt.number}:\n{question_body(prompt)}\n{question_reply(prompt, answers)}"
              for prompt in prompts]
    return "\n\n".join((lead, *blocks, "Each question needs its own reply."))


def waiting_on(prompt: OpenPrompt) -> str:
    """How the list names one open prompt: its kind and number, marked when only the Mac can approve it."""
    unapprovable = prompt.kind is PromptKind.APPROVAL and not prompt.approvable_by_text
    return f"{prompt.kind.value} {prompt.number}{AT_THE_MAC_MARK if unapprovable else ''}"


def compose_session_list(listed: Iterable[tuple[SwitchedOnSession, tuple[OpenPrompt, ...]]]) -> str:
    """`/s`'s answer: one line per switched-on session, its mode and what it waits on, or NO_SESSIONS_TEXT."""
    lines = []
    for session, prompts in listed:
        waiting = ", ".join(waiting_on(prompt) for prompt in prompts) or NOTHING_WAITING
        lines.append(f"Session {session.number}, {one_line_label(session.label)} ({MODE_NAMES[session.answers]}): "
                     f"{waiting}")
    return "\n".join(lines) or NO_SESSIONS_TEXT


def waiting_names(numbers: Sequence[int]) -> str:
    """How a saved line names the questions still waiting: `question 4`, `questions 4 and 5`, `questions 4, 5 and 6`."""
    if not numbers:
        return UNKNOWN_WAITING
    if len(numbers) == 1:
        return f"question {numbers[0]}"
    return f"questions {', '.join(str(number) for number in numbers[:-1])} and {numbers[-1]}"


def compose_saved(number: int, waiting: Sequence[int], *, retried: bool) -> str:
    """The line for question *number* of a batch, saved, with the questions still *waiting* by their numbers."""
    lead = "Saved after a retry" if retried else "Saved"
    return SAVED_TEMPLATE.format(lead=lead, number=number, waiting=waiting_names(waiting))


def compose_not_confirmed(sent: str | SentKind, number: int, *, retried: bool) -> str:
    """The line for *sent* to prompt or session *number*, sent (twice, when *retried*) and not confirmed."""
    what = SENT_NAMES[SentKind(sent)].format(number=number)
    return NOT_CONFIRMED_TEMPLATE.format(what=what, times=" twice" if retried else "")


def ended_another_way_line(outcome: str) -> str:
    """The fixed words for a wait the session reported ending with *outcome*, not the one sent."""
    if outcome in ANSWERED_OUTCOMES:
        return ENDED_ANSWERED_TEXT
    if outcome in TIMED_OUT_OUTCOMES:
        return ENDED_TIMED_OUT_TEXT
    if outcome in CANCELLED_OUTCOMES:
        return ENDED_CANCELLED_TEXT
    return ENDED_WITHOUT_ANSWER_TEXT


def compose_settled(settled: Settled, number: int, waiting: Sequence[int] = ()) -> str:
    """The reply for what was confirmed of an action on prompt or session *number*.

    A done line comes from a `Confirmed` alone. *waiting* holds the board's numbers of the
    batch questions a `Saved` answer leaves waiting.
    """
    if isinstance(settled, Confirmed):
        return (DONE_AFTER_RETRY_LINES if settled.retried else DONE_LINES)[settled.done]
    if isinstance(settled, Saved):
        return compose_saved(number, waiting, retried=settled.retried)
    if isinstance(settled, EndedAnotherWay):
        return ended_another_way_line(settled.outcome)
    if isinstance(settled, NotConfirmed):
        return compose_not_confirmed(settled.sent, number, retried=settled.retried)
    return NOTHING_DONE_LINES[settled.reason]


def settled_word(settled: Settled) -> str:
    """One word for the log that holds nothing of the text: how the action settled."""
    if isinstance(settled, Confirmed):
        return f"{settled.done.value}_after_retry" if settled.retried else settled.done.value
    if isinstance(settled, Saved):
        return "saved_after_retry" if settled.retried else "saved"
    if isinstance(settled, EndedAnotherWay):
        return "ended_another_way"
    if isinstance(settled, NotConfirmed):
        return "not_confirmed_after_retry" if settled.retried else "not_confirmed"
    if settled.reason is NothingDoneReason.UNREACHABLE:
        return f"failed: {settled.detail}"
    return settled.reason.value
