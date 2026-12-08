"""The one place the plugin speaks to the gateway, for a session switched on at the Mac.

Two things end here, off the gateway's event loop, each through the gateway's own client
protocol: reading the prompt a switched-on session has just opened, so the listener texts the
gateway's own words for it and records its id (`read_new_prompt`), and a session command
(`session_grammar`) that acts on a session (`act`). Each finds the gateway that serves the
session's own profile, attaches to the session as a second client with `session.resume`, and
reads its open prompts from the attach; an action then sends exactly one of
`clarify.respond`, `approval.respond` or `session.interrupt`. Hermes's own client does the
handshake (`hermes_cli.gateway_client.connect_gateway`: a single-use ticket from the gateway's
control socket, then its WebSocket), as the CLI and the TUI use it.

The narrowing is this module's to enforce, because nothing in Hermes narrows a client: the
ticket that lets it answer a prompt would also let it send a session a new instruction or
start one (the design note, "What Hermes offers"). So:

- `send` holds a closed list of four methods (ALLOWED_METHODS) and refuses any other before
  it reaches the socket;
- an approval is answered `once` or `deny` (APPROVAL_CHOICES), never for the session or
  always;
- an answer goes only to the prompt whose id the board recorded when its text went out, and
  only while the attach still shows it open with the recorded kind; nothing is sent otherwise;
- the ticket names the session's own profile and reaches no other: this module never
  asks for a wider one.

The words read are the attach's own, which Hermes redacts when it records the prompt
(`gateway/session_pending_controls.py`, `register` and `register_clarify`, through
`gateway.run._redact_approval_command`). Nothing here logs; a result's reason is an
exception's type, with Hermes's bounded refusal code when it gave one, or one of this module's
fixed words, and never a question, an answer, a command or an id.
"""

from __future__ import annotations

import asyncio
import enum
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
ALLOWED_METHODS = frozenset({METHOD_ANSWER_APPROVAL, METHOD_ANSWER_QUESTION, METHOD_ATTACH, METHOD_INTERRUPT})
CHOICE_DENY = "deny"
CHOICE_ONCE = "once"
APPROVAL_CHOICES = frozenset({CHOICE_DENY, CHOICE_ONCE})
# How Hermes names a pending prompt's kind, and the field that holds its words
# (gateway/session_pending_controls.py).
HERMES_APPROVAL_KIND = "approval"
HERMES_QUESTION_KIND = "clarify"
WORDS_FIELD = {HERMES_APPROVAL_KIND: "command", HERMES_QUESTION_KIND: "question"}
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


class MethodRefusedError(Exception):
    """A method, or an approval choice, outside the closed list. A bug here, never a gateway's answer."""


class Outcome(enum.Enum):
    """How an action ended."""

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
class StopTurn:
    """Interrupt the session's current turn."""


SessionAction = AnswerQuestion | AnswerApproval | StopTurn


@dataclass(frozen=True)
class GatewayPrompt:
    """One open prompt as the gateway holds it: its id, and its own words and offered choices."""

    prompt_id: str
    text: str  # an approval's command, or a question's question
    choices: tuple[str, ...] = ()  # a question's offered choices, as the attach lists them


@dataclass(frozen=True)
class PromptRead:
    """What a read found: the one new prompt, or None and a bounded word on why."""

    prompt: GatewayPrompt | None
    reason: str = ""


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


def gateway_prompt(prompt: dict, kind: str) -> GatewayPrompt | None:
    """*prompt*'s id and words, or None when it lacks usable ids or words to text."""
    words = prompt.get(WORDS_FIELD[kind])
    if not has_usable_ids(prompt) or not isinstance(words, str) or not words.strip():
        return None
    offered = prompt.get("choices") if kind == HERMES_QUESTION_KIND else None
    choices = tuple(choice for choice in offered if isinstance(choice, str) and choice.strip()) \
        if isinstance(offered, list) else ()
    return GatewayPrompt(prompt_id=prompt["prompt_id"], text=words, choices=choices)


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
                 prompt_wait_delays: tuple[float, ...] = PROMPT_WAIT_DELAYS):
        self._connect = connect
        self._find_endpoint = find_endpoint
        self._prompt_wait_delays = prompt_wait_delays

    def read_new_prompt(self, target: SessionTarget, kind: str, numbered: frozenset[str]) -> PromptRead:
        """The one open prompt of *kind* in *target* whose id is not in *numbered*. Blocking: call it off the loop.

        Attaches once and reads the open prompts, again after each of the wait's pauses while
        none of the kind is new. Two or more new ones, or one without usable ids or words, end
        the read with no prompt: the event cannot be told which is its own.
        """
        try:
            endpoint = self._find_endpoint(target.profile)
        except (OSError, TimeoutError, ValueError) as error:
            return PromptRead(None, failure_reason(error))
        try:
            return asyncio.run(self._read_new_prompt(endpoint, target.session_id, kind, numbered))
        except (OSError, TimeoutError, ValueError) as error:
            return PromptRead(None, failure_reason(error))

    async def _read_new_prompt(self, endpoint: Any, session_id: str, kind: str, numbered: frozenset[str]) -> PromptRead:
        async with asyncio.timeout(ACTION_TIMEOUT_SECONDS), self._connect(endpoint) as client:
            for pause in (*self._prompt_wait_delays, None):
                snapshot = await send(client, METHOD_ATTACH, session_id=session_id, omit_messages=True)
                new = [prompt for prompt in prompts_of_kind(snapshot, kind) if prompt.get("prompt_id") not in numbered]
                if len(new) > 1:
                    return PromptRead(None, MORE_THAN_ONE_PROMPT)
                if new:
                    prompt = gateway_prompt(new[0], kind)
                    return PromptRead(prompt) if prompt is not None else PromptRead(None, UNUSABLE_PROMPT)
                if pause is not None:
                    await asyncio.sleep(pause)
        return PromptRead(None, NO_OPEN_PROMPT)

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
            kind = HERMES_QUESTION_KIND if isinstance(action, AnswerQuestion) else HERMES_APPROVAL_KIND
            prompt = the_recorded_prompt(snapshot, kind, action.prompt_id)
            if prompt is None:
                return ActionResult(Outcome.NOT_OPEN)
            ids = {"session_id": session_id, "execution_generation": prompt["execution_generation"],
                   "prompt_id": prompt["prompt_id"]}
            if isinstance(action, AnswerQuestion):
                answered = await send(client, METHOD_ANSWER_QUESTION, **ids, answer=action.words)
            else:
                choice = CHOICE_ONCE if action.approve else CHOICE_DENY
                answered = await send(client, METHOD_ANSWER_APPROVAL, **ids, choice=choice)
        resolved = isinstance(answered, dict) and answered.get("status") == RESOLVED_STATUS
        return ActionResult(Outcome.DONE if resolved else Outcome.NOT_OPEN)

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
