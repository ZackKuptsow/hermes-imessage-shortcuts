"""What the listener is posted, checked before anything else sees it.

The Message automation sends one request per text: `POST` with the shared secret in
`X-Hermes-Secret` and a JSON object of three strings, `sender`, `sent_at` and `text` (the
household assistant's contract, so one Shortcut shape serves both automations). A send
request, from a loopback caller such as n8n's alarms, is the same secret and a JSON object
of two strings, `to` and `text`. A question, from another profile's `imessage-questions`
plugin, is a secret of its own and a JSON object of two strings, `question` and `session`.
A session event, from the same plugin under the same secret, is a JSON object whose `event`
names one of four (`parse_session_event`). The secret is compared first, in constant time;
the body is read only after it matches.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime

from .session_board import AnswerMode, PromptKind

# A `session_on`'s optional field: what a text may answer the session's questions with.
ANSWERS_FIELD = "answers"
FIELD_NAMES = ("sender", "sent_at", "text")
MAXIMUM_BODY_BYTES = 65_536
# A `prompt_closed`'s optional field: the session's own word for how the wait ended.
OUTCOME_FIELD = "outcome"
OUTCOME_PATTERN = re.compile(r"[a-z_]{1,40}")
QUESTION_FIELD_NAMES = ("question", "session")
SECRET_HEADER = "X-Hermes-Secret"  # noqa: S105 -- a header name, not a secret
SECRET_MINIMUM_LENGTH = 32
SEND_FIELD_NAMES = ("text", "to")


class MalformedMessageError(ValueError):
    """A body that is not a JSON object of the strings its route takes."""


@dataclass(frozen=True)
class PostedMessage:
    """One text as the Shortcut handed it over; the sender is not yet canonical."""

    sender: str
    sent_at: str
    text: str

    def key(self) -> str:
        """An identifier for duplicate detection: the same sender, moment and text give the same key."""
        joined = "\x1f".join((self.sender, self.sent_at, self.text))
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def secret_matches(expected: str, presented: str | None) -> bool:
    """True when *presented* is exactly *expected*, compared in constant time.

    An *expected* shorter than the minimum never matches, so a blank or short secret in the
    configuration fails closed instead of admitting a blank header.
    """
    if presented is None or len(expected) < SECRET_MINIMUM_LENGTH:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), presented.encode("utf-8"))


def is_a_moment(value: str) -> bool:
    """True when *value* is an ISO 8601 moment with its time and its offset.

    The household function refuses the same (its `request.py`). A date alone reads as a
    naive midnight, so the offset is what refuses it. A Format Date action given no date
    writes "", which would give every repeat of a text one key: Hermes then refuses the
    repeat as a changed copy of the first (`admission_conflict`) and texts back an error.
    """
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return False
    return moment.tzinfo is not None


@dataclass(frozen=True)
class QuestionRequest:
    """One question a session is waiting on, as its profile's plugin posted it."""

    question: str
    session: str


@dataclass(frozen=True)
class SendRequest:
    """One text a loopback caller asks to have sent; the recipient is not yet canonical."""

    text: str
    to: str


def read_string_fields(raw: bytes, names: tuple[str, ...]) -> dict[str, str]:
    """The fields *names* out of a request body that must be a JSON object of strings.

    Raises:
        MalformedMessageError: the body is too long, not UTF-8 JSON, not an object, or a
            field is missing or not a string. The message never quotes the body.
    """
    if len(raw) > MAXIMUM_BODY_BYTES:
        raise MalformedMessageError("the body is too long")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MalformedMessageError("the body is not UTF-8 JSON") from error
    if not isinstance(document, dict):
        raise MalformedMessageError("the body is not a JSON object")
    values = {}
    for name in names:
        value = document.get(name)
        if not isinstance(value, str):
            raise MalformedMessageError(f"the field {name!r} is missing or not a string")
        values[name] = value
    return values


def parse_posted_message(raw: bytes) -> PostedMessage:
    """Read the three strings out of a posted text's body.

    Raises:
        MalformedMessageError: the body is not an object of the three strings
            (`read_string_fields`), or `sent_at` is not a moment with its time and offset.
    """
    values = read_string_fields(raw, FIELD_NAMES)
    if not is_a_moment(values["sent_at"]):
        raise MalformedMessageError("the field 'sent_at' is not a moment with its time and offset")
    return PostedMessage(**values)


def parse_send_request(raw: bytes) -> SendRequest:
    """Read the two strings out of a send request's body.

    An empty text is not malformed: `imsg.send_message` refuses it, and the listener says so.

    Raises:
        MalformedMessageError: the body is not an object of the two strings (`read_string_fields`).
    """
    return SendRequest(**read_string_fields(raw, SEND_FIELD_NAMES))


def parse_question_request(raw: bytes) -> QuestionRequest:
    """Read the two strings out of a question's body.

    A blank session label is taken: the text then names no session.

    Raises:
        MalformedMessageError: the body is not an object of the two strings
            (`read_string_fields`), or the question holds no words: its text would ask nothing.
    """
    values = read_string_fields(raw, QUESTION_FIELD_NAMES)
    if not values["question"].strip():
        raise MalformedMessageError("the field 'question' holds no words")
    return QuestionRequest(**values)


@dataclass(frozen=True)
class SessionOn:
    """A session switched on at the Mac: its id, its profile, a short label, and what a text may answer with."""

    session_id: str
    profile: str
    label: str
    answers: AnswerMode = AnswerMode.CHOICES


@dataclass(frozen=True)
class SessionOff:
    """A session switched off at the Mac."""

    session_id: str


@dataclass(frozen=True)
class PromptOpened:
    """A switched-on session started waiting on a question or an approval.

    *text* is the poster's copy, redacted by Hermes. It is checked here and then never texted
    or kept: the listener texts the copy it reads from the session's gateway instead.
    """

    session_id: str
    request_id: str
    kind: PromptKind
    text: str


@dataclass(frozen=True)
class PromptClosed:
    """A switched-on session's prompt ended, answered anywhere or timed out.

    *outcome* is the session's own word for how the wait ended (Hermes's
    `on_human_input_resolved` hook's `outcome`, as the asking plugin posts it), or empty when
    the event carried none. It is the session's report the confirm stage reads
    (`session_reports`); alone it never makes a reply say an action happened.
    """

    session_id: str
    request_id: str
    outcome: str = ""


SessionEvent = SessionOn | SessionOff | PromptOpened | PromptClosed
# Each event's string fields, the ones that must hold more than whitespace marked True.
SESSION_EVENT_FIELDS: dict[str, tuple[type, dict[str, bool]]] = {
    "prompt_closed": (PromptClosed, {"request_id": True, "session_id": True}),
    "prompt_opened": (PromptOpened, {"kind": True, "request_id": True, "session_id": True, "text": True}),
    "session_off": (SessionOff, {"session_id": True}),
    "session_on": (SessionOn, {"label": False, "profile": True, "session_id": True}),
}


def session_event_name(event: SessionEvent) -> str:
    """The `event` word *event* was posted under."""
    return next(name for name, (event_type, _) in SESSION_EVENT_FIELDS.items() if isinstance(event, event_type))


def has_unsendable_character(value: str) -> bool:
    """True when *value* holds a NUL or a lone surrogate, which imsg cannot be handed."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return "\x00" in value


def read_answer_mode(raw: bytes) -> AnswerMode:
    """A `session_on` body's `answers`: CHOICES when the field is absent.

    Raises:
        MalformedMessageError: the field is there and is not exactly `choices` or `words`.
            The message names the field, never its value.
    """
    value = json.loads(raw.decode("utf-8")).get(ANSWERS_FIELD, AnswerMode.CHOICES.value)
    if not isinstance(value, str):
        raise MalformedMessageError(f"the field {ANSWERS_FIELD!r} is not a string")
    try:
        return AnswerMode(value)
    except ValueError as error:
        raise MalformedMessageError(f"the field {ANSWERS_FIELD!r} is neither 'choices' nor 'words'") from error


def read_outcome(raw: bytes) -> str:
    """A `prompt_closed` body's `outcome`: empty when the field is absent.

    Raises:
        MalformedMessageError: the field is there and is not a bounded word (OUTCOME_PATTERN).
            The message names the field, never its value.
    """
    document = json.loads(raw.decode("utf-8"))
    if OUTCOME_FIELD not in document:
        return ""
    value = document[OUTCOME_FIELD]
    if not isinstance(value, str) or not OUTCOME_PATTERN.fullmatch(value):
        raise MalformedMessageError(f"the field {OUTCOME_FIELD!r} is not a bounded word")
    return value


def parse_session_event(raw: bytes) -> SessionEvent:
    """Read one of the four session events out of a body, refusing anything else.

    A blank label is taken: the texts then name the session as "a session". A `session_on`
    with no `answers` takes choices only (`read_answer_mode`).

    Raises:
        MalformedMessageError: the body is not an object (`read_string_fields`), its `event`
            is not one of the four, a field the event takes is missing or not a string, an
            id or the profile is empty, the prompt's text holds no words, the kind is
            neither `question` nor `approval`, a `session_on`'s `answers` is there and is
            neither `choices` nor `words`, a `prompt_closed`'s `outcome` is there and is not a
            bounded word (`read_outcome`), or any field holds a NUL or a lone surrogate.
            The message names the field, never its value.
    """
    event = read_string_fields(raw, ("event",))["event"]
    if event not in SESSION_EVENT_FIELDS:
        raise MalformedMessageError("the field 'event' is not one of the four session events")
    event_type, required = SESSION_EVENT_FIELDS[event]
    values = read_string_fields(raw, tuple(sorted(required)))
    for name, must_hold_words in required.items():
        if has_unsendable_character(values[name]):
            raise MalformedMessageError(f"the field {name!r} holds a NUL or a lone surrogate")
        if must_hold_words and not values[name].strip():
            raise MalformedMessageError(f"the field {name!r} is empty")
    fields: dict[str, object] = dict(values)
    if "kind" in values:
        try:
            fields["kind"] = PromptKind(values["kind"])
        except ValueError as error:
            raise MalformedMessageError("the field 'kind' is neither 'question' nor 'approval'") from error
    if event_type is SessionOn:
        fields[ANSWERS_FIELD] = read_answer_mode(raw)
    if event_type is PromptClosed:
        fields[OUTCOME_FIELD] = read_outcome(raw)
    return event_type(**fields)
