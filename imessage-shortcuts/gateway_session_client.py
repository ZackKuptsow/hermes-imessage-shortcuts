"""The one place the plugin speaks to the gateway, for a session switched on at the Mac.

A session command (`session_grammar`) that acts on a session ends here, off the gateway's
event loop: find the gateway that serves the session's own profile, attach to the session as
a second client with `session.resume`, read its open prompts from the attach, and send
exactly one of `clarify.respond`, `approval.respond` or `session.interrupt`. Hermes's own
client does the handshake (`hermes_cli.gateway_client.connect_gateway`: a single-use ticket
from the gateway's control socket, then its WebSocket), as the CLI and the TUI use it.

The narrowing is this module's to enforce, because nothing in Hermes narrows a client: the
ticket that lets it answer a prompt would also let it send a session a new instruction or
start one (the design note, "What Hermes offers"). So:

- `send` holds a closed list of four methods (ALLOWED_METHODS) and refuses any other before
  it reaches the socket;
- an approval is answered `once` or `deny` (APPROVAL_CHOICES), never for the session or
  always;
- an answer goes only to a session whose attach shows exactly one open prompt of the kind
  the board recorded, and nothing is sent otherwise;
- the ticket names the session's own profile and reaches no other: this module never
  asks for a wider one.

Nothing here logs; a result's reason is an exception's type, with Hermes's bounded refusal
code when it gave one, and never a question, an answer, a command or an id.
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
# How Hermes names a pending prompt's kind (gateway/session_pending_controls.py).
HERMES_APPROVAL_KIND = "approval"
HERMES_QUESTION_KIND = "clarify"
RESOLVED_STATUS = "resolved"
# The whole action, attach and answer, past which it is given up as failed.
ACTION_TIMEOUT_SECONDS = 60
# Hermes's own test for a refusal code it may forward (`_bounded_reason`, hermes_cli/gateway_client.py).
BOUNDED_REASON = re.compile(r"[A-Za-z0-9_]{1,80}")


class MethodRefusedError(Exception):
    """A method, or an approval choice, outside the closed list. A bug here, never a gateway's answer."""


class Outcome(enum.Enum):
    """How an action ended."""

    DONE = "done"  # the gateway took the answer, the verdict or the stop
    FAILED = "failed"  # the gateway could not be found or reached, or refused
    NOT_OPEN = "not_open"  # the session has no single open prompt of that kind: nothing was sent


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
    """Answer the session's one open question with *words*."""

    words: str


@dataclass(frozen=True)
class AnswerApproval:
    """Approve the session's one open approval once, or deny it."""

    approve: bool


@dataclass(frozen=True)
class StopTurn:
    """Interrupt the session's current turn."""


SessionAction = AnswerQuestion | AnswerApproval | StopTurn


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


def the_one_prompt(snapshot: Any, kind: str) -> dict | None:
    """The attach's single open prompt of *kind* with usable ids, or None when there is not exactly one."""
    prompts = snapshot.get("prompts") if isinstance(snapshot, dict) else None
    matching = [prompt for prompt in prompts or () if isinstance(prompt, dict) and prompt.get("kind") == kind]
    if len(matching) != 1:
        return None
    prompt = matching[0]
    prompt_id, generation = prompt.get("prompt_id"), prompt.get("execution_generation")
    if not isinstance(prompt_id, str) or not prompt_id or type(generation) is not int:
        return None
    return prompt


class GatewaySessionClient:
    """Acts on one switched-on session through the gateway's client protocol."""

    def __init__(self, *, find_endpoint: Callable[[str], Any] = find_hermes_endpoint,
                 connect: Callable[[Any], AbstractAsyncContextManager[Any]] = connect_hermes_gateway):
        self._connect = connect
        self._find_endpoint = find_endpoint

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
            prompt = the_one_prompt(snapshot, kind)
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
