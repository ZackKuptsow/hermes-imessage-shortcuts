"""The one place the plugin speaks to the gateway, for a session switched on at the Mac.

Two things end here, off the gateway's event loop, each through the gateway's own client
protocol: reading the prompt a switched-on session has just opened, so the listener texts the
gateway's own words for it and records its id (`read_new_prompt`), and a session command
(`session_grammar`) that acts on a session (`act`). Each finds the gateway that serves the
session's own profile, attaches to the session as a second client with `session.resume`, and
reads what the session waits on from the attach; an action then sends exactly one of
`clarify.respond`, `clarify.lock`, `approval.respond` or `session.interrupt`. Hermes's own
client does the handshake (`hermes_cli.gateway_client.connect_gateway`: a single-use ticket
from the gateway's control socket, then its WebSocket), as the CLI and the TUI use it.

The attach offers a session's question in one of two places. A question the gateway parks as
a pending control is one of its `prompts` (kind `clarify`), answered with `clarify.respond`.
A question asked of a viewer that takes the clarify tool's questions as one batch (the TUI,
Desktop and the classic CLI declare `clarify_batch` on the turns they submit) is one server
request under `open_requests` (method `clarify`, `gateway/session_clarify_batch.py`), each of
its questions answered on its own with `clarify.lock` (`gateway/session_clarify_lock.py`);
the lock that leaves no question unanswered settles the request. No other server request
(`sudo`, `secret`, a Desktop window request) is ever read, and no response frame is ever sent
to one.

The narrowing is this module's to enforce, because nothing in Hermes narrows a client: the
ticket that lets it answer a prompt would also let it send a session a new instruction or
start one (the design note, "What Hermes offers"). So:

- `send` holds a closed list of five methods (ALLOWED_METHODS) and refuses any other before
  it reaches the socket;
- an approval is answered `once` or `deny` (APPROVAL_CHOICES), never for the session or
  always;
- an approval is approved once only when the gateway's own `choices` for it list `session`
  (`may_be_approved_by_text`), which Hermes never lists for a command its guard refused: read
  when its text goes out, and again on the attach that answers it; a deny needs only the
  prompt still open;
- an answer goes only to the prompt whose id the board recorded when its text went out, and
  only while the attach still shows it open with the recorded kind (a batch question: its
  request still listed with its question id); nothing is sent otherwise;
- a pick (`PickChoice`, `LockChoice`) carries a choice's number and the count of choices
  texted, never a string: the answer sent is the choice's own string from the same attach
  that found the question open (`picked_choice`), and nothing is sent when that attach lists
  another number of choices or no such choice;
- the ticket names the session's own profile and reaches no other: this module never
  asks for a wider one.

The words read are the attach's own. Hermes force-redacts a pending control's as it records
it (`gateway/session_pending_controls.py`, `register` and `register_clarify`, through
`gateway.run._redact_approval_command`), but a batch request carries the clarify tool's
display copy, redacted only while the profile's `security.redact_secrets` is on
(`tools/clarify_tool.py`, `prose`), so each of its questions and choices is passed through
the same forced redaction here (`hermes_display_redaction`) before it can be texted, and a
read whose redaction fails texts nothing. Nothing here logs; a result's reason is an
exception's type, with Hermes's bounded refusal code when it gave one, or one of this module's
fixed words, and never a question, an answer, a command or an id.
"""

from __future__ import annotations

import asyncio
import enum
import json
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

METHOD_ANSWER_APPROVAL = "approval.respond"
METHOD_ANSWER_QUESTION = "clarify.respond"
METHOD_ATTACH = "session.resume"
METHOD_INTERRUPT = "session.interrupt"
METHOD_LOCK_ANSWER = "clarify.lock"
ALLOWED_METHODS = frozenset({METHOD_ANSWER_APPROVAL, METHOD_ANSWER_QUESTION, METHOD_ATTACH, METHOD_INTERRUPT,
                             METHOD_LOCK_ANSWER})
CHOICE_DENY = "deny"
CHOICE_ONCE = "once"
APPROVAL_CHOICES = frozenset({CHOICE_DENY, CHOICE_ONCE})
# The choices Hermes records for a pending approval (gateway/session_pending_controls.py,
# `register`): once and deny always, session and always only when the guard did not refuse the
# command and a wider grant is allowed. A text may approve only one that lists session.
CHOICE_SESSION = "session"
HERMES_APPROVAL_CHOICES = frozenset({CHOICE_DENY, CHOICE_ONCE, CHOICE_SESSION, "always"})
# How Hermes names a pending prompt's kind, and the field that holds its words
# (gateway/session_pending_controls.py).
HERMES_APPROVAL_KIND = "approval"
HERMES_QUESTION_KIND = "clarify"
WORDS_FIELD = {HERMES_APPROVAL_KIND: "command", HERMES_QUESTION_KIND: "question"}
# The one server request read: a batch of questions (gateway/session_clarify_batch.py).
HERMES_BATCH_METHOD = "clarify"
LOCKED_STATUS = "ok"  # clarify.lock's answer when it took the answer (ClarifyLockStatus)
RESOLVED_STATUS = "resolved"
# The whole action, attach and answer, past which it is given up as failed.
ACTION_TIMEOUT_SECONDS = 60
# Hermes fires the hook the asking plugin posts from before the gateway records the prompt
# (docs/session-commands.md, "The events"), so a prompt the first attach does not show is
# looked for again after each of these pauses: eight attaches on one connection, 10 seconds in
# all, before the read gives up. The asking plugin waits 150 seconds for its answer.
PROMPT_WAIT_DELAYS = (0.25, 0.5, 1.0, 2.0, 2.0, 2.0, 2.25)
# Hermes's own test for a refusal code it may forward (`_bounded_reason`, hermes_cli/gateway_client.py).
BOUNDED_REASON = re.compile(r"[A-Za-z0-9_]{1,80}")
# Why a read found no prompt to text: fixed words, never the prompt's.
NO_OPEN_PROMPT = "no_open_prompt"
MORE_THAN_ONE_PROMPT = "more_than_one_prompt"
UNUSABLE_PROMPT = "unusable_prompt"
NOT_REDACTED = "not_redacted"


class MethodRefusedError(Exception):
    """A method, or an approval choice, outside the closed list. A bug here, never a gateway's answer."""


class Outcome(enum.Enum):
    """How an action ended."""

    AT_THE_MAC = "at_the_mac"  # the approval no longer lists session, so it is approved only at the Mac: nothing sent
    DONE = "done"  # the gateway took the answer, the verdict or the stop
    FAILED = "failed"  # the gateway could not be found or reached, or refused
    NOT_OPEN = "not_open"  # the recorded prompt is no longer open with its kind: nothing was sent


@dataclass(frozen=True)
class ActionResult:
    """An action's outcome, and for a failure a bounded word on why."""

    outcome: Outcome
    reason: str = ""


@dataclass(frozen=True)
class SessionTarget:
    """The session to act on, and the profile whose gateway authority holds it."""

    profile: str
    session_id: str


@dataclass(frozen=True)
class AnswerQuestion:
    """Answer the session's open question *prompt_id* with *words*."""

    prompt_id: str
    words: str


@dataclass(frozen=True)
class AnswerApproval:
    """Approve the session's open approval *prompt_id* once, or deny it."""

    prompt_id: str
    approve: bool


@dataclass(frozen=True)
class LockAnswer:
    """Answer question *question_id* of the session's open batch request *request_id* with *words*."""

    request_id: str
    question_id: str
    words: str


@dataclass(frozen=True)
class StopTurn:
    """Interrupt the session's current turn."""


@dataclass(frozen=True)
class PickChoice:
    """Pick choice *choice* (from 1) of the session's open question *prompt_id*, texted with *choice_count* choices.

    It carries no words: the choice's string is taken from the fresh attach (`picked_choice`).
    """

    prompt_id: str
    choice: int
    choice_count: int


@dataclass(frozen=True)
class LockChoice:
    """Pick choice *choice* (from 1) of question *question_id* of batch request *request_id*, of *choice_count* texted.

    It carries no words: the choice's string is taken from the fresh attach (`picked_choice`).
    """

    request_id: str
    question_id: str
    choice: int
    choice_count: int


SessionAction = AnswerQuestion | AnswerApproval | LockAnswer | PickChoice | LockChoice | StopTurn


@dataclass(frozen=True)
class GatewayPrompt:
    """One open prompt as the gateway holds it: its id, and its own words and offered choices.

    For a question of a batch request, *prompt_id* is the request's id and *question_id* the
    question's own id in it; for a pending prompt, *question_id* is empty. *approvable_by_text*
    is true only for an approval a text may approve once (`may_be_approved_by_text`).
    """

    prompt_id: str
    text: str  # an approval's command, or a question's question
    choices: tuple[str, ...] = ()  # a question's offered choices, as the attach lists them
    question_id: str = ""
    multi_select: bool = False  # a question that takes several choices at the Mac
    approvable_by_text: bool = False


@dataclass(frozen=True)
class PromptRead:
    """What a read found: the new prompt, or a batch's questions in order; none, and a bounded word on why."""

    prompts: tuple[GatewayPrompt, ...] = ()
    reason: str = ""


def hermes_display_redaction(text: str) -> str:
    """Hermes's redaction for a prompt shown to a person, forced on whatever the profile's setting.

    The function and the force the human-input hooks apply to every prompt they hand a plugin
    (`tools/human_input_hooks.py`, `_redacted`; `approval/human_input_hooks.py` at v0.23.6).

    Raises:
        ImportError: outside Hermes's interpreter. The read then texts nothing.
    """
    from agent.redact import redact_approval_display

    return redact_approval_display(text, force=True)


def find_hermes_endpoint(profile: str, *, profile_home: Callable[[str], Path] | None = None) -> Any:
    """The running gateway's endpoint for *profile*, through Hermes's discovery, never starting one.

    `discover_gateway_endpoint` reads the control socket and spawns nothing. The endpoint's
    `control_home` is filled with the profile's own home when discovery leaves it empty (a
    profile whose gateway is its own, as the default profile's is), so the ticket is asked of
    that home's socket and not of the texting profile's, whose home this thread may carry.

    Args:
        profile: the profile that runs the session, as the event route recorded it.
        profile_home: maps a profile name to its home; Hermes's `get_profile_dir` when None.
            Tests pass their own, so no home is ever derived from the environment there.

    Raises:
        ValueError: the name is not a profile's (Hermes's `get_profile_dir`).
        ConnectionError: no running gateway Hermes's client may attach to serves the profile.
    """
    from dataclasses import replace

    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint

    if profile_home is None:
        from hermes_cli.profiles import get_profile_dir as profile_home
    home = profile_home(profile)
    discovery = discover_gateway_endpoint(home)
    endpoint = discovery.endpoint
    if endpoint is None or not attachable(discovery):
        raise ConnectionError(f"no attachable gateway ({discovery.state})")
    return replace(endpoint, control_home=endpoint.control_home or str(home))


def connect_hermes_gateway(endpoint: Any) -> AbstractAsyncContextManager[Any]:
    """Hermes's own client, attached to *endpoint* as it is: its ticket names the endpoint's profile."""
    from hermes_cli.gateway_client import connect_gateway

    return connect_gateway(endpoint)


async def send(client: Any, method: str, **params: Any) -> Any:
    """Send one request on *client*, refusing any method outside the closed list.

    Raises:
        MethodRefusedError: *method* is not one of ALLOWED_METHODS, or an approval's choice
            is not one of APPROVAL_CHOICES. Nothing is sent.
    """
    if method not in ALLOWED_METHODS:
        raise MethodRefusedError("a method outside the closed list")
    if method == METHOD_ANSWER_APPROVAL and params.get("choice") not in APPROVAL_CHOICES:
        raise MethodRefusedError("an approval choice other than once or deny")
    return await client.rpc(method, **params)


def failure_reason(error: BaseException) -> str:
    """An exception's type, with its text only when that is a bounded refusal code."""
    text = str(error)
    if BOUNDED_REASON.fullmatch(text):
        return f"{type(error).__name__}: {text}"
    return type(error).__name__


def prompts_of_kind(snapshot: Any, kind: str) -> list[dict]:
    """The attach's open prompts of *kind*, as it lists them."""
    prompts = snapshot.get("prompts") if isinstance(snapshot, dict) else None
    return [prompt for prompt in prompts or () if isinstance(prompt, dict) and prompt.get("kind") == kind]


def has_usable_ids(prompt: dict) -> bool:
    """Whether *prompt* carries a prompt id and an execution generation a respond can name."""
    prompt_id, generation = prompt.get("prompt_id"), prompt.get("execution_generation")
    return isinstance(prompt_id, str) and bool(prompt_id) and type(generation) is int


def offered_choices(question: dict) -> tuple[str, ...]:
    """A question's offered choices that are words, as the attach lists them."""
    offered = question.get("choices")
    if not isinstance(offered, list):
        return ()
    return tuple(choice for choice in offered if isinstance(choice, str) and choice.strip())


def has_words(value: Any) -> bool:
    """Whether *value* is a string with something in it to text."""
    return isinstance(value, str) and bool(value.strip())


def may_be_approved_by_text(prompt: dict) -> bool:
    """Whether approval *prompt*, as the attach lists it, may be approved once by a text.

    Only when the gateway's own `choices` for it list `session` beside `once`: Hermes adds
    session (and always) only when the guard did not refuse the command and a wider grant is
    allowed, so a command its guard refused (`smart_denied`) is never one. The attach carries
    no other sign of the refusal, and the other prompts offered once or deny alone (an edit
    proposal, a protected-file write, a narrowed MCP elicitation) read the same and are treated
    the same. Fails closed: a missing or non-list `choices`, a choice Hermes does not record,
    or an `edit` proposal, which Hermes always cuts to once or deny, is not approvable.
    """
    choices = prompt.get("choices")
    if not isinstance(choices, list) or "edit" in prompt:
        return False
    if not all(isinstance(choice, str) and choice in HERMES_APPROVAL_CHOICES for choice in choices):
        return False
    return CHOICE_ONCE in choices and CHOICE_SESSION in choices


def gateway_prompt(prompt: dict, kind: str) -> GatewayPrompt | None:
    """*prompt*'s id and words, or None when it lacks usable ids or words to text."""
    words = prompt.get(WORDS_FIELD[kind])
    if not has_usable_ids(prompt) or not has_words(words):
        return None
    choices = offered_choices(prompt) if kind == HERMES_QUESTION_KIND else ()
    return GatewayPrompt(prompt_id=prompt["prompt_id"], text=words, choices=choices,
                         multi_select=kind == HERMES_QUESTION_KIND and prompt.get("multi_select") is True,
                         approvable_by_text=kind == HERMES_APPROVAL_KIND and may_be_approved_by_text(prompt))


def batch_requests(snapshot: Any) -> list[dict]:
    """The attach's open server requests that are batches of questions; every other request is left unread."""
    requests = snapshot.get("open_requests") if isinstance(snapshot, dict) else None
    if not isinstance(requests, list):
        return []
    return [request for request in requests
            if isinstance(request, dict) and request.get("method") == HERMES_BATCH_METHOD]


def batch_questions(request: dict) -> tuple[dict, ...] | None:
    """The batch request's questions, or None unless its id and every question's own id and words are usable.

    A question id must be unique in its request, since a lock names it alone.
    """
    request_id, params = request.get("id"), request.get("params")
    questions = params.get("questions") if isinstance(params, dict) else None
    if not has_words(request_id) or not isinstance(questions, list) or not questions:
        return None
    if not all(isinstance(question, dict) and has_words(question.get("qid")) and has_words(question.get("question"))
               for question in questions):
        return None
    if len({question["qid"] for question in questions}) != len(questions):
        return None
    return tuple(questions)


def batch_prompts(request: dict, redact: Callable[[str], str]) -> tuple[GatewayPrompt, ...] | None:
    """Each question of a batch request, its words and choices passed through *redact*; None when one is unusable."""
    questions = batch_questions(request)
    if questions is None:
        return None
    prompts = []
    for question in questions:
        words = redact(question["question"])
        choices = tuple(shown for shown in (redact(choice) for choice in offered_choices(question)) if has_words(shown))
        if not has_words(words):
            return None
        prompts.append(GatewayPrompt(prompt_id=request["id"], text=words, choices=choices,
                                     question_id=question["qid"], multi_select=question.get("multi_select") is True))
    return tuple(prompts)


def the_recorded_batch_question(snapshot: Any, request_id: str, question_id: str) -> dict | None:
    """Question *question_id* of the one usable batch request *request_id* the attach lists, or None."""
    matching = [request for request in batch_requests(snapshot) if request.get("id") == request_id]
    questions = batch_questions(matching[0]) if len(matching) == 1 else None
    return next((question for question in questions or () if question["qid"] == question_id), None)


def picked_choice(question: dict, choice: int, choice_count: int) -> str | None:
    """The answer a pick of *choice* sends, from *question* as the fresh attach holds it; None when it cannot be sent.

    What Hermes's clients send when a person picks a choice: the choice's string exactly as
    the question's `choices` holds it (the first marked "(Recommended)", which Hermes strips
    and maps back to its own raw choice, `tools/clarify_tool.py` `_clean_answer` and
    `_result`), and for a multi-select question a JSON array of that one string, as the TUI,
    the classic CLI and Hermes's own typed-number reading send it. None unless the attach
    lists exactly *choice_count* choices, every one a string with words, and *choice* is one
    of them: a question whose choices changed since its text went out is not picked from.
    """
    offered = question.get("choices")
    if not isinstance(offered, list) or len(offered) != choice_count or not all(has_words(item) for item in offered):
        return None
    if not 1 <= choice <= choice_count:
        return None
    picked = offered[choice - 1]
    return json.dumps([picked], ensure_ascii=False) if question.get("multi_select") is True else picked


def the_recorded_prompt(snapshot: Any, kind: str, prompt_id: str) -> dict | None:
    """The attach's open prompt of *kind* whose id is *prompt_id*, with usable ids, or None."""
    matching = [prompt for prompt in prompts_of_kind(snapshot, kind) if prompt.get("prompt_id") == prompt_id]
    if len(matching) != 1 or not has_usable_ids(matching[0]):
        return None
    return matching[0]


class GatewaySessionClient:
    """Acts on one switched-on session through the gateway's client protocol."""

    def __init__(self, *, find_endpoint: Callable[[str], Any] = find_hermes_endpoint,
                 connect: Callable[[Any], AbstractAsyncContextManager[Any]] = connect_hermes_gateway,
                 prompt_wait_delays: tuple[float, ...] = PROMPT_WAIT_DELAYS,
                 redact: Callable[[str], str] = hermes_display_redaction):
        self._connect = connect
        self._find_endpoint = find_endpoint
        self._prompt_wait_delays = prompt_wait_delays
        self._redact = redact

    def read_new_prompt(self, target: SessionTarget, kind: str, numbered: frozenset[str]) -> PromptRead:
        """What *target* has newly opened of *kind*, not under an id in *numbered*. Blocking: call it off the loop.

        Attaches once and reads the open prompts, and for a question the open batch requests
        too, again after each of the wait's pauses while nothing of the kind is new. One new
        prompt gives that prompt; one new batch request gives each of its questions. Two or
        more new ones together (prompts, requests, or one of each), or one without usable ids
        or words, end the read with none: the event cannot be told which is its own.
        """
        try:
            endpoint = self._find_endpoint(target.profile)
        except (OSError, TimeoutError, ValueError) as error:
            return PromptRead((), failure_reason(error))
        try:
            return asyncio.run(self._read_new_prompt(endpoint, target.session_id, kind, numbered))
        except (OSError, TimeoutError, ValueError) as error:
            return PromptRead((), failure_reason(error))

    async def _read_new_prompt(self, endpoint: Any, session_id: str, kind: str, numbered: frozenset[str]) -> PromptRead:
        async with asyncio.timeout(ACTION_TIMEOUT_SECONDS), self._connect(endpoint) as client:
            for pause in (*self._prompt_wait_delays, None):
                snapshot = await send(client, METHOD_ATTACH, session_id=session_id, omit_messages=True)
                new = [prompt for prompt in prompts_of_kind(snapshot, kind) if prompt.get("prompt_id") not in numbered]
                asked = [request for request in batch_requests(snapshot) if request.get("id") not in numbered] \
                    if kind == HERMES_QUESTION_KIND else []
                if len(new) + len(asked) > 1:
                    return PromptRead((), MORE_THAN_ONE_PROMPT)
                if new:
                    prompt = gateway_prompt(new[0], kind)
                    return PromptRead((prompt,)) if prompt is not None else PromptRead((), UNUSABLE_PROMPT)
                if asked:
                    return self._read_batch(asked[0])
                if pause is not None:
                    await asyncio.sleep(pause)
        return PromptRead((), NO_OPEN_PROMPT)

    def _read_batch(self, request: dict) -> PromptRead:
        try:
            prompts = batch_prompts(request, self._redact)
        except Exception:  # noqa: BLE001 -- any failure to redact texts nothing: a raw secret never goes out
            return PromptRead((), NOT_REDACTED)
        return PromptRead(prompts) if prompts is not None else PromptRead((), UNUSABLE_PROMPT)

    def act(self, target: SessionTarget, action: SessionAction) -> ActionResult:
        """Carry out *action* on *target*. Blocking: call it off the event loop (`asyncio.to_thread`)."""
        try:
            endpoint = self._find_endpoint(target.profile)
        except (OSError, TimeoutError, ValueError) as error:
            return ActionResult(Outcome.FAILED, failure_reason(error))
        try:
            return asyncio.run(self._act(endpoint, target.session_id, action))
        except (OSError, TimeoutError, ValueError) as error:
            # Hermes's client errors (GatewayClientError and GatewayRPCError) are ValueErrors.
            return ActionResult(Outcome.FAILED, failure_reason(error))

    async def _act(self, endpoint: Any, session_id: str, action: SessionAction) -> ActionResult:
        async with asyncio.timeout(ACTION_TIMEOUT_SECONDS), self._connect(endpoint) as client:
            snapshot = await send(client, METHOD_ATTACH, session_id=session_id, omit_messages=True)
            if isinstance(action, StopTurn):
                return await self._interrupt(client, session_id, snapshot)
            if isinstance(action, (LockAnswer, LockChoice)):
                return await self._lock(client, snapshot, action)
            kind = HERMES_APPROVAL_KIND if isinstance(action, AnswerApproval) else HERMES_QUESTION_KIND
            prompt = the_recorded_prompt(snapshot, kind, action.prompt_id)
            if prompt is None:
                return ActionResult(Outcome.NOT_OPEN)
            ids = {"session_id": session_id, "execution_generation": prompt["execution_generation"],
                   "prompt_id": prompt["prompt_id"]}
            if isinstance(action, AnswerApproval):
                if action.approve and not may_be_approved_by_text(prompt):
                    return ActionResult(Outcome.AT_THE_MAC)  # checked again on this attach, not only at the text
                choice = CHOICE_ONCE if action.approve else CHOICE_DENY
                answered = await send(client, METHOD_ANSWER_APPROVAL, **ids, choice=choice)
            else:
                answer = (action.words if isinstance(action, AnswerQuestion)
                          else picked_choice(prompt, action.choice, action.choice_count))
                if answer is None:
                    return ActionResult(Outcome.NOT_OPEN)
                answered = await send(client, METHOD_ANSWER_QUESTION, **ids, answer=answer)
        resolved = isinstance(answered, dict) and answered.get("status") == RESOLVED_STATUS
        return ActionResult(Outcome.DONE if resolved else Outcome.NOT_OPEN)

    @staticmethod
    async def _lock(client: Any, snapshot: Any, action: LockAnswer | LockChoice) -> ActionResult:
        """Lock one batch question's answer, while the attach still lists its request with that question.

        A pick's answer is the choice's string from this same attach (`picked_choice`). Hermes
        keeps a lock editable until the last question of the request is locked, so a second
        answer to the same question while the request is open replaces the first.
        """
        question = the_recorded_batch_question(snapshot, action.request_id, action.question_id)
        if question is None:
            return ActionResult(Outcome.NOT_OPEN)
        answer = (action.words if isinstance(action, LockAnswer)
                  else picked_choice(question, action.choice, action.choice_count))
        if answer is None:
            return ActionResult(Outcome.NOT_OPEN)
        locked = await send(client, METHOD_LOCK_ANSWER, request_id=action.request_id,
                            question_id=action.question_id, answer=answer)
        taken = isinstance(locked, dict) and locked.get("status") == LOCKED_STATUS
        return ActionResult(Outcome.DONE if taken else Outcome.NOT_OPEN)

    @staticmethod
    async def _interrupt(client: Any, session_id: str, snapshot: Any) -> ActionResult:
        generation = snapshot.get("execution_generation") if isinstance(snapshot, dict) else None
        if type(generation) is not int:
            return ActionResult(Outcome.FAILED, "no_execution_generation")
        await send(client, METHOD_INTERRUPT, session_id=session_id, execution_generation=generation)
        return ActionResult(Outcome.DONE)


# The listener's client: Hermes's discovery and Hermes's own client.
DEFAULT_CLIENT = GatewaySessionClient()


def act_on_session(target: SessionTarget, action: SessionAction) -> ActionResult:
    """Carry out *action* on *target* with Hermes's client. Blocking: call it off the event loop."""
    return DEFAULT_CLIENT.act(target, action)


def read_new_prompt(target: SessionTarget, kind: str, numbered: frozenset[str]) -> PromptRead:
    """The prompt *target* has just opened, read with Hermes's client. Blocking: call it off the event loop."""
    return DEFAULT_CLIENT.read_new_prompt(target, kind, numbered)
