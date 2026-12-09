"""iMessage through the Mac Studio's Shortcuts automation, as a Hermes platform.

Zack's Message automation posts each of his texts to a listener on the loopback address;
Hermes answers in a session per handle, and imsg sends the answer back to him from the
assistant's account (smart-home AHS-10, stage two; household-assistant ADR 0077).

Three walls keep anyone else out, any one of which is enough:

- the automation fires only for Zack's handle;
- this adapter drops every sender not on the allow-list file before the gateway sees the
  message, and refuses to start when the file and the gateway's allow list disagree;
- `send` refuses any handle not on the file, so not even a pairing code goes elsewhere.

It also refuses to start in any Hermes profile but `imessage`, the texting profile on the
Mac's Ollama (smart-home ADR 0034). Enabled in the default profile by hand, it stays off
rather than let that profile's cloud model answer Zack's texts.

A text reaches household_forward and memory alone (smart-home ADR 0035). The adapter
refuses to start, and refuses each text, while the profile would let one reach anything
else (`check_profile_toolsets`); it pins those two as every text's toolsets
(`toolsets_for_source`), whatever the saved list says by then; and a text's slash command
runs only when it is one of TEXT_COMMANDS, any other reaching the model as words.

`POST /imessage/send` sends one text to a handle on the allow list without the model, so
n8n's alarms reach Zack's phone through the gateway's existing Automation grant. It is
reached by a loopback caller holding the secret, never by a text, and the model has no tool
that calls it: it gives a text no reach beyond the two toolsets (smart-home ADR 0035). It
leaves the way a reply does (`_send_text`), so the third wall holds for it too.

`POST /imessage/question` texts the first handle on the allow list a question that a session
in another profile is waiting on, posted by that profile's `imessage-questions` plugin. The
route exists only while IMESSAGE_SHORTCUTS_QUESTION_SECRET is set, and takes that secret
alone: the other profile holds no key that posts a text as Zack or sends to a handle it
names. The question goes out and nothing comes back in: it opens no session here, and a
reply to it is a text like any other.

A 204 says why it dropped a request in X-Imessage-Dropped, one of DropReason's words, so
n8n can alarm on a sender drop and not on a duplicate or an empty text.

A text that is exactly one of the household service's fixed phrases goes to that service and
never to the gateway, once every check on the text has passed, so the model sees neither it nor
the answer (smart-home ADR 0037). If the forward cannot run, the text goes to the gateway as
before. If it runs and fails, Zack is texted the outcome's fixed summary.

Session control is off unless the profile sets IMESSAGE_SHORTCUTS_SESSION_CONTROL, beside a
question secret (docs/session-commands.md). While it is on, `POST /imessage/session` takes the
`imessage-questions` plugin's four events under the question secret and keeps the board of
switched-on sessions and their open prompts (`session_board`), texting each prompt as it
opens in the words the session's gateway holds for it, read through the gateway's client
protocol, never in the words posted; and a text whose first token is `/s` goes, once every check on the text has passed, to
`session_control` and never to the gateway: it lists the board, or picks a question's choice
(or, in a session switched on with words, answers it), approves once, denies or stops one
switched-on session through the gateway's own client protocol (`gateway_session_client`, a
closed list of five methods). While it is off, both behave as before: the route answers 404
and `/s` reaches the model as words.

Nothing here logs a text, a handle or the secret.
"""

from __future__ import annotations

import asyncio
import enum
import logging
from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import hermes_yaml  # its YAMLError is what Hermes's config reader raises on a broken file
from aiohttp import web
from gateway.config import Platform, PlatformConfig
from gateway.platforms._shared import get_scoped_secret
from gateway.platforms.base import BasePlatformAdapter, SendResult
from gateway.platforms.event import MessageEvent, MessageType
from gateway.platforms.helpers import MessageDeduplicator, send_chunks, strip_markdown
from hermes_cli.config import get_config_path
from hermes_constants import get_hermes_home

from . import (
    allowed_toolsets,
    fixed_phrases,
    gateway_session_client,
    handles,
    held_texts,
    household,
    imsg,
    inbound,
    question_text,
    session_board,
    session_confirm,
    session_control,
    session_grammar,
    session_reports,
    session_text,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8645
DELIVERED_CHUNKS_KEY = "delivered_chunks"  # send_chunks's count on a partial send; the 502 body reuses the name
DROPPED_HEADER = "X-Imessage-Dropped"
ENV_ALLOW_ALL = "IMESSAGE_SHORTCUTS_ALLOW_ALL_USERS"
ENV_ALLOWED_USERS = "IMESSAGE_SHORTCUTS_ALLOWED_USERS"
ENV_HOST = "IMESSAGE_SHORTCUTS_HOST"
ENV_IMSG = "IMESSAGE_SHORTCUTS_IMSG"
ENV_PORT = "IMESSAGE_SHORTCUTS_PORT"
ENV_QUESTION_SECRET = "IMESSAGE_SHORTCUTS_QUESTION_SECRET"  # noqa: S105 -- an env name, not a secret
ENV_SECRET = "IMESSAGE_SHORTCUTS_SECRET"  # noqa: S105 -- an env name, not a secret
ENV_SESSION_CONTROL = "IMESSAGE_SHORTCUTS_SESSION_CONTROL"
INGRESS_PATH = "/imessage"
LOG_PREFIX = "[imessage_shortcuts]"
LOOPBACK_ADDRESSES = frozenset({"127.0.0.1", "::1"})
MAX_MESSAGE_LENGTH = 4000
PARTIAL_OVERFLOW_KEY = "partial_overflow"  # send_chunks's mark of a send that failed after earlier chunks landed
PLATFORM_NAME = "imessage_shortcuts"
# The session route's answer when a prompt's own copy could not be read from its session:
# nothing was texted and nothing went on the board (docs/http-api.md, "Session events").
PROMPT_NOT_READ_STATUS = 424
QUESTION_PATH = "/imessage/question"
# A session command's reply is sent again only while imsg reports it never started: at most
# three sends, a second apart (`_send_session_reply`).
REPLY_RETRY_PAUSE_SECONDS = 1.0
REPLY_SEND_ATTEMPTS = 3
ROUTED_FAILURE_TEXT = "Something went wrong reaching the household assistant, so that may not have been done."
SEND_PATH = "/imessage/send"
SESSION_PATH = "/imessage/session"
# The gateway commands a text may run (smart-home ADR 0035): a fresh session, stopping a
# reply, and the two replies to /new's confirmation. Any other reaches the model as words.
TEXT_COMMANDS = frozenset({"approve", "cancel", "new", "reset", "stop"})
TOTAL_CHUNKS_KEY = "total_chunks"  # send_chunks's count on a partial send; the 502 body reuses the name
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})

logger = logging.getLogger(__name__)


class StartupRefusedError(Exception):
    """A configuration this adapter will not serve; the message says which part."""


class DropReason(enum.Enum):
    """Why a 204 dropped a request, as its X-Imessage-Dropped header says: a closed list."""

    DUPLICATE = "duplicate"
    EMPTY = "empty"  # the ingress only: the send endpoint answers an empty text 400
    SENDER = "sender"  # on the send endpoint, the recipient
    SESSION = "session"  # the session route only: an event about a session that is not switched on


def dropped_response(reason: DropReason) -> web.Response:
    """The 204 for a dropped request, saying why. No other answer carries the header."""
    return web.Response(status=204, headers={DROPPED_HEADER: reason.value})


@dataclass(frozen=True)
class TextSent:
    """How one text fared on its way out: what `send` returns, and why it failed when it did.

    The reasons ride beside the result, not in its `raw_response`: once that is a dict the
    gateway classifies a failed send from it alone (`gateway.relay.egress.declined_send`).
    """

    result: SendResult
    disposition: str | None = None  # imsg's word for the chunk it did not send
    refusal: imsg.SendRefusedError | None = None  # imsg.send_message's, when imsg never ran

    def failure_body(self) -> dict[str, object]:
        """The send endpoint's 502 body: imsg's disposition, never the text.

        After a send that failed past its first chunk it also says how many chunks imsg
        reported `sent` before the one that failed, of how many in all, read from the counts
        Hermes's `send_chunks` puts in `raw_response`. A failure on the first chunk sets none,
        so its body is the disposition alone.
        """
        body: dict[str, object] = {"disposition": self.disposition or imsg.DISPOSITION_UNKNOWN}
        progress = self.result.raw_response
        if isinstance(progress, dict) and progress.get(PARTIAL_OVERFLOW_KEY):
            body[DELIVERED_CHUNKS_KEY] = progress[DELIVERED_CHUNKS_KEY]
            body[TOTAL_CHUNKS_KEY] = progress[TOTAL_CHUNKS_KEY]
        return body


@dataclass(frozen=True)
class StartupSettings:
    """What the adapter serves with, once every check has passed."""

    allowed: tuple[str, ...]
    host: str
    imsg_path: Path
    port: int
    question_secret: str = field(repr=False)  # "" while the listener takes no questions
    secret: str = field(repr=False)
    session_control: bool = False  # IMESSAGE_SHORTCUTS_SESSION_CONTROL, off unless set


def allow_list_path() -> Path:
    """The allow-list file: the handles this platform takes texts from and sends to."""
    return get_hermes_home() / handles.ALLOW_LIST_RELATIVE_PATH


def check_texting_profile() -> None:
    """Refuse unless Hermes is serving the texting profile, `<root>/profiles/imessage`.

    In a profile the gateway serves, Hermes's home is that profile's own directory, set for
    `connect` and every reconnect; the default profile's home is the root itself.

    Raises:
        StartupRefusedError: the serving profile is not the texting profile.
    """
    home = get_hermes_home()
    if (home.parent.name, home.name) != (handles.PROFILES_DIRECTORY, handles.TEXTING_PROFILE):
        raise StartupRefusedError(
            f"this platform serves the {handles.TEXTING_PROFILE} profile alone (smart-home ADR 0034), "
            f"not the one at {home}: disable the plugin there and enable it in the texting profile "
            "(README, \"Install\")")


def read_profile_config() -> dict:
    """The serving profile's settings as the gateway reads them each turn.

    Hermes's own reader applies the managed overlay and ${VAR} expansion, and with
    `fail_closed` raises on a broken file instead of serving its last good copy.

    Raises:
        allowed_toolsets.ToolsetsRefusedError: the profile's config.yaml is missing or
            cannot be read; the message names the error's type, never the file's text.
    """
    from hermes_cli.config_effective import load_user_config_effective  # the gateway's reader (gateway/run.py)

    path = get_config_path()
    if not path.is_file():
        raise allowed_toolsets.ToolsetsRefusedError(
            f"cannot read {path} to check the platform's toolsets: it is missing")
    try:
        return load_user_config_effective(path, fail_closed=True)
    except (OSError, ValueError, hermes_yaml.YAMLError) as error:
        raise allowed_toolsets.ToolsetsRefusedError(
            f"cannot read {path} to check the platform's toolsets ({type(error).__name__})") from error


def resolve_platform_toolsets(config: dict) -> set[str]:
    """The toolsets Hermes's resolver turns on for this platform with the two pinned, as each turn here runs."""
    from hermes_cli.tools_config import _get_platform_tools  # as gateway/run_turn.py calls it

    saved_lists = dict(config.get(allowed_toolsets.PLATFORM_TOOLSETS_KEY) or {})
    saved_lists[PLATFORM_NAME] = sorted(allowed_toolsets.ALLOWED_TOOLSETS)
    return set(_get_platform_tools({**config, allowed_toolsets.PLATFORM_TOOLSETS_KEY: saved_lists}, PLATFORM_NAME))


def check_profile_toolsets() -> None:
    """Refuse unless the serving profile lets a text reach household_forward and memory alone.

    Checks the settings a text's reach is built from, then the toolsets Hermes's resolver
    turns on, which can include ones no setting names (a toolset shipped in an upgrade,
    another plugin's). Run at start and for every text: the gateway rereads the file each turn.

    Raises:
        allowed_toolsets.ToolsetsRefusedError: the config.yaml cannot be read, or a text
            could reach another toolset (smart-home ADR 0035).
    """
    config = read_profile_config()
    allowed_toolsets.check_platform_toolsets(config, PLATFORM_NAME)
    extra = sorted(resolve_platform_toolsets(config) - allowed_toolsets.ALLOWED_TOOLSETS)
    if extra:
        raise allowed_toolsets.ToolsetsRefusedError(
            f"Hermes resolves {', '.join(extra)} for this platform beyond the two a text may reach: "
            f"decline or disable it {allowed_toolsets.REFUSAL_HINT}")


def read_startup_settings() -> StartupSettings:
    """Check the configuration and return what the adapter serves with.

    Raises:
        StartupRefusedError: the profile is not the texting profile, its config.yaml
            cannot be read, a text could reach a toolset beyond the two, the host is not
            a loopback address, a secret is short, the question secret is the Shortcut's,
            session control is on without a question secret, the allow-all switch is on,
            the allow lists disagree, or imsg is missing.
    """
    check_texting_profile()
    try:
        check_profile_toolsets()
    except allowed_toolsets.ToolsetsRefusedError as error:
        raise StartupRefusedError(str(error)) from error
    host = get_scoped_secret(ENV_HOST, DEFAULT_HOST).strip()
    if host not in LOOPBACK_ADDRESSES:
        raise StartupRefusedError(f"{ENV_HOST} must be a loopback address, 127.0.0.1 or ::1 (smart-home ADR 0002)")
    port_text = get_scoped_secret(ENV_PORT, str(DEFAULT_PORT)).strip()
    if not port_text.isdigit():
        raise StartupRefusedError(f"{ENV_PORT} is not a port number")
    secret = get_scoped_secret(ENV_SECRET, "").strip()
    if len(secret) < inbound.SECRET_MINIMUM_LENGTH:
        raise StartupRefusedError(f"{ENV_SECRET} is shorter than {inbound.SECRET_MINIMUM_LENGTH} characters")
    question_secret = get_scoped_secret(ENV_QUESTION_SECRET, "").strip()
    if question_secret and len(question_secret) < inbound.SECRET_MINIMUM_LENGTH:
        raise StartupRefusedError(
            f"{ENV_QUESTION_SECRET} is shorter than {inbound.SECRET_MINIMUM_LENGTH} characters")
    if question_secret == secret:
        # The profile that asks holds the question secret; this one posts texts as the owner.
        raise StartupRefusedError(f"{ENV_QUESTION_SECRET} must not be {ENV_SECRET}'s value: give it its own")
    session_control = get_scoped_secret(ENV_SESSION_CONTROL, "").strip().lower() in TRUTHY_VALUES
    if session_control and not question_secret:
        # The events that fill the board come under the question secret; without one it stays empty.
        raise StartupRefusedError(f"{ENV_SESSION_CONTROL} is on without {ENV_QUESTION_SECRET}: set both, or neither")
    if get_scoped_secret(ENV_ALLOW_ALL, "").strip().lower() in TRUTHY_VALUES:
        raise StartupRefusedError(f"{ENV_ALLOW_ALL} is on; this platform serves the allow list alone")
    try:
        allowed = handles.read_allowed_handles(allow_list_path())
        gateway_allowed = {handles.canonical_handle(entry)
                           for entry in get_scoped_secret(ENV_ALLOWED_USERS, "").split(",") if entry.strip()}
    except (handles.AllowListError, handles.InvalidHandleError) as error:
        raise StartupRefusedError(f"the allow list cannot be read: {error}") from error
    if gateway_allowed != set(allowed):
        raise StartupRefusedError(f"{ENV_ALLOWED_USERS} and {allow_list_path()} must list the same handles")
    try:
        imsg_path = imsg.find_imsg(get_scoped_secret(ENV_IMSG, "").strip() or None)
    except imsg.ImsgMissingError as error:
        raise StartupRefusedError(str(error)) from error
    return StartupSettings(allowed=allowed, host=host, imsg_path=imsg_path, port=int(port_text),
                           question_secret=question_secret, secret=secret, session_control=session_control)


class ImessageShortcutsAdapter(BasePlatformAdapter):
    """Zack's texts in from the Message automation; Hermes's answers out through imsg."""

    MAX_MESSAGE_LENGTH = MAX_MESSAGE_LENGTH
    splits_long_messages = True

    def __init__(self, config: PlatformConfig):
        super().__init__(config, Platform(PLATFORM_NAME))
        self._deduplicator = MessageDeduplicator()
        self._runner: web.AppRunner | None = None
        self._settings: StartupSettings | None = None  # None whenever the last start was refused

    async def connect(self, *, is_reconnect: bool = False) -> bool:
        """Check the configuration, then listen on the loopback address."""
        try:
            settings = read_startup_settings()
        except StartupRefusedError as error:
            self._settings = None
            logger.error(f"{LOG_PREFIX} not starting: {error}")
            self._set_fatal_error("imessage_shortcuts_refused", str(error), retryable=False)
            return False
        application = web.Application(client_max_size=inbound.MAXIMUM_BODY_BYTES)
        application.router.add_post(INGRESS_PATH, self._handle_post)
        application.router.add_post(SEND_PATH, self._handle_send)
        if settings.question_secret:
            application.router.add_post(QUESTION_PATH, self._handle_question)
        if settings.session_control and settings.question_secret:
            application.router.add_post(SESSION_PATH, self._handle_session_event)
        self._runner = web.AppRunner(application, access_log=None)
        await self._runner.setup()
        self._settings = settings
        try:
            await web.TCPSite(self._runner, settings.host, settings.port).start()
        except OSError as error:
            self._settings = None
            await self._runner.cleanup()
            self._runner = None
            logger.error(f"{LOG_PREFIX} cannot listen on {settings.host}:{settings.port}: {error.strerror}")
            self._set_fatal_error("imessage_shortcuts_bind", f"cannot listen on {settings.host}:{settings.port}",
                                  retryable=True)
            return False
        self._running = True
        self._mark_connected()
        logger.info(f"{LOG_PREFIX} listening on {settings.host}:{settings.port}{INGRESS_PATH} and {SEND_PATH} "
                    f"for {len(settings.allowed)} handle(s)")
        if settings.question_secret:
            logger.info(f"{LOG_PREFIX} taking other profiles' questions on {QUESTION_PATH}")
        if settings.session_control:
            logger.info(f"{LOG_PREFIX} session control is on: taking session events on {SESSION_PATH}, "
                        "and /s texts go to the switched-on sessions")
        return True

    async def disconnect(self) -> None:
        """Stop listening."""
        self._settings = None
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        self._running = False
        self._mark_disconnected()

    def toolsets_for_source(self, source) -> list[str]:
        """Every text's toolsets: the two, whatever the saved list says now (smart-home ADR 0035)."""
        return sorted(allowed_toolsets.ALLOWED_TOOLSETS)

    def _admit(self, request: web.Request, *, as_a_question: bool = False) -> StartupSettings | web.Response:
        """The settings to serve *request* with, or the refusal it gets before its body is read.

        Every route checks first, in this order: 403 from a peer off the loopback address, 503
        while the platform is not serving, 401 without the right secret. The question route
        takes the question secret alone, and the other two the Shortcut's alone, so the
        profile that asks questions holds no key that posts a text as the owner.
        """
        if request.remote not in LOOPBACK_ADDRESSES:
            return web.Response(status=403)
        settings = self._settings
        if settings is None:
            return web.Response(status=503)
        expected = settings.question_secret if as_a_question else settings.secret
        if not inbound.secret_matches(expected, request.headers.get(inbound.SECRET_HEADER)):
            logger.warning(f"{LOG_PREFIX} refused a request without the right secret")
            return web.Response(status=401)
        return settings

    async def _handle_post(self, request: web.Request) -> web.Response:
        """Take one posted text: 401 without the secret, 400 when malformed, 204 when dropped, 202 when taken.

        A 204's X-Imessage-Dropped says why: `sender`, `empty` or `duplicate`. 403 from a peer
        off the loopback address; 503 while the platform is not serving, or once the profile
        would let a text reach a toolset beyond the two. A taken text goes to the household
        service when it is exactly a fixed phrase (`_route_fixed_phrase`); with session control on,
        one whose first token is `/s` to the session handler (`_answer_session_command`); any
        other to the gateway.
        """
        settings = self._admit(request)
        if isinstance(settings, web.Response):
            return settings
        try:
            posted = inbound.parse_posted_message(await request.read())
        except inbound.MalformedMessageError as error:
            logger.warning(f"{LOG_PREFIX} refused a request: {error}")
            return web.Response(status=400)
        try:
            sender = handles.canonical_handle(posted.sender)
        except handles.InvalidHandleError:
            sender = ""
        if sender not in settings.allowed:
            logger.warning(f"{LOG_PREFIX} dropped a text from a sender not on the allow list")
            return dropped_response(DropReason.SENDER)
        try:
            await asyncio.to_thread(check_profile_toolsets)
        except allowed_toolsets.ToolsetsRefusedError as error:
            logger.error(f"{LOG_PREFIX} refused a text: {error}")
            return web.Response(status=503)
        if not posted.text.strip():
            return dropped_response(DropReason.EMPTY)
        if self._deduplicator.is_duplicate(posted.key()):
            return dropped_response(DropReason.DUPLICATE)
        if settings.session_control and session_grammar.is_session_command(posted.text):
            # A session command: never a turn, never held for the household forward.
            self._run_in_background(self._answer_session_command(settings, sender, posted.text))
            return web.Response(status=202)
        message_id = posted.key()[:16]
        # household_forward posts this text, found by the id the gateway binds for its turn.
        held_texts.LATEST_TEXTS.hold(sender, message_id, posted.text)
        source = self.build_source(chat_id=sender, chat_name="iMessage", chat_type="dm", user_id=sender,
                                   user_name="Zack", message_id=message_id)
        event = MessageEvent(text=posted.text, message_type=MessageType.TEXT, source=source, message_id=message_id)
        if event.is_command() and event.get_command() not in TEXT_COMMANDS:
            event.allow_gateway_control = False  # it reaches the model as words (smart-home ADR 0035)
        handling = (self._route_fixed_phrase(settings, posted, sender, event)
                    if fixed_phrases.is_fixed_phrase(posted.text) else self.handle_message(event))
        self._run_in_background(handling)
        return web.Response(status=202)

    def _run_in_background(self, handling: Coroutine[Any, Any, None]) -> None:
        """Run *handling* after the Shortcut has its answer, holding the task until it ends."""
        task = asyncio.create_task(handling)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _answer_session_command(self, settings: StartupSettings, sender: str, text: str) -> None:
        """Carry out a session command and text the sender its one line back, composed from what was confirmed.

        The log gets the outcome's word alone. An unexpected failure gets its type, and the line
        saying the command may or may not have reached the session: it can come after the
        action call went out, so it never says nothing was done.
        """
        calls = session_confirm.SessionCalls(act=gateway_session_client.act_on_session,
                                             look=gateway_session_client.look_at_session)
        try:
            reply = await session_control.answer_session_text(text, session_board.BOARD, calls,
                                                              session_reports.REPORTS)
        except Exception as error:  # noqa: BLE001 -- nothing awaits this task, so a raise would lose the reply
            logger.error(f"{LOG_PREFIX} a session command failed: {type(error).__name__}")
            await self._send_session_reply(settings, sender, session_text.UNSURE_TEXT, "unsure")
            return
        logger.info(f"{LOG_PREFIX} answered a session command: {reply.outcome}")
        await self._send_session_reply(settings, sender, reply.text, reply.outcome)

    async def _send_session_reply(self, settings: StartupSettings, sender: str, text: str, outcome: str) -> None:
        """Send a session command's one reply, trying again only while imsg reports it never started.

        At most REPLY_SEND_ATTEMPTS sends, REPLY_RETRY_PAUSE_SECONDS apart. A send that may have
        gone out (imsg timed out or reported another failure, or a chunk of the reply already
        went) is not repeated: that could text the line twice. A failure is logged by the reply's
        outcome word and the number of sends.
        """
        attempts = 0
        while attempts < REPLY_SEND_ATTEMPTS:
            if attempts:
                await asyncio.sleep(REPLY_RETRY_PAUSE_SECONDS)
            attempts += 1
            sent = await self._send_text(settings, sender, text)
            if sent.result.success:
                return
            progress = sent.result.raw_response
            partly_sent = isinstance(progress, dict) and bool(progress.get(PARTIAL_OVERFLOW_KEY))
            if sent.refusal is not None or sent.disposition != imsg.DISPOSITION_NOT_STARTED or partly_sent:
                break
        logger.error(f"{LOG_PREFIX} a session reply was not sent ({outcome}) after {attempts} attempt(s)")

    async def _route_fixed_phrase(self, settings: StartupSettings, posted: inbound.PostedMessage, sender: str,
                                  event: MessageEvent) -> None:
        """Post a fixed phrase to the household service, around the model (smart-home ADR 0037).

        The post carries the message's own moment, so the function's duplicate check holds for a
        repeated delivery. The gateway gets the text only when the forward cannot run. Zack is told
        of any other failure, in words that hold no household data, and the log gets one line.
        """
        forward_settings = household.ForwardSettings(
            allow_list_path=allow_list_path(),
            function_url_path=get_hermes_home() / household.FUNCTION_URL_RELATIVE_PATH,
            imsg_path=settings.imsg_path)
        try:
            outcome = await asyncio.to_thread(household.forward_household_command, posted.text, forward_settings,
                                              clock=lambda: posted.sent_at)
        except household.ForwardError as error:
            logger.warning(f"{LOG_PREFIX} handed a fixed phrase to the gateway: {error}")
            await self.handle_message(event)
            return
        except Exception as error:  # noqa: BLE001 -- nothing awaits this task, so a raise would lose the text silently
            # The type alone: an error's text can hold whatever it was given.
            logger.error(f"{LOG_PREFIX} a routed fixed phrase failed: {type(error).__name__}")
            await self._send_text(settings, sender, ROUTED_FAILURE_TEXT)
            return
        if outcome.delivered or outcome.nothing_to_send:
            logger.info(f"{LOG_PREFIX} routed a fixed phrase to the household service: HTTP {outcome.status}")
            return
        logger.error(f"{LOG_PREFIX} a routed fixed phrase failed: {outcome.summary}")
        await self._send_text(settings, sender, outcome.summary)

    async def _handle_send(self, request: web.Request) -> web.Response:
        """Send one text for a loopback caller with the secret, to a handle on the allow list.

        403, 503 and 401 as the ingress answers them, and 400 when malformed, when there is
        no text, or when the text holds a character imsg cannot be handed (a NUL or a lone
        surrogate): the caller composed it, so either is the caller's bug, which a 204
        would pass off as success. A 204 with X-Imessage-Dropped `sender` for a recipient off
        the allow list. 202 when imsg reported `sent`; 502 when it did not, with imsg's
        disposition in a JSON body, and the chunk counts when it failed partway
        (`TextSent.failure_body`). No session, no duplicate check and no toolset check:
        this is a send, not a text to Hermes, and the alarm about a widened profile, whose
        texts the ingress answers 503, must still go out. That holds until the next
        connect, whose start checks refuse the profile and leave both routes answering 503.
        """
        settings = self._admit(request)
        if isinstance(settings, web.Response):
            return settings
        try:
            send_request = inbound.parse_send_request(await request.read())
        except inbound.MalformedMessageError as error:
            logger.warning(f"{LOG_PREFIX} refused a send request: {error}")
            return web.Response(status=400)
        sent = await self._send_text(settings, send_request.to, send_request.text)
        if isinstance(sent.refusal, imsg.RecipientRefusedError):
            return dropped_response(DropReason.SENDER)
        if isinstance(sent.refusal, (imsg.EmptyTextRefusedError, imsg.UnsendableTextRefusedError)):
            logger.warning(f"{LOG_PREFIX} refused a send request: its text cannot be sent")
            return web.Response(status=400)
        if not sent.result.success:
            return web.json_response(sent.failure_body(), status=502)
        logger.info(f"{LOG_PREFIX} sent a text for a loopback caller")
        return web.Response(status=202)

    async def _handle_question(self, request: web.Request) -> web.Response:
        """Text one question a session in another profile is waiting on, to the first handle on the allow list.

        The route exists only while a question secret is set, so without one aiohttp answers
        404. 403, 503 and 401 as the other routes answer them, with the question secret in
        place of the Shortcut's; 400 when malformed, when the question holds no words, or when
        it holds a character imsg cannot be handed. 202 when imsg reported `sent`; 502 when it
        did not, with imsg's disposition in a JSON body as the send endpoint gives it. No
        session, no duplicate check and no toolset check: the question is a text out, composed
        here (`question_text`), and nothing of it reaches this profile's model.
        """
        settings = self._admit(request, as_a_question=True)
        if isinstance(settings, web.Response):
            return settings
        try:
            asked = inbound.parse_question_request(await request.read())
        except inbound.MalformedMessageError as error:
            logger.warning(f"{LOG_PREFIX} refused a question: {error}")
            return web.Response(status=400)
        text = question_text.compose_question_text(asked.question, asked.session)
        sent = await self._send_text(settings, settings.allowed[0], text)
        if isinstance(sent.refusal, imsg.UnsendableTextRefusedError):
            logger.warning(f"{LOG_PREFIX} refused a question: its text cannot be sent")
            return web.Response(status=400)
        if not sent.result.success:
            return web.json_response(sent.failure_body(), status=502)
        logger.info(f"{LOG_PREFIX} texted a question for another profile's session")
        return web.Response(status=202)

    async def _handle_session_event(self, request: web.Request) -> web.Response:
        """Apply one of the `imessage-questions` plugin's session events to the board.

        The route exists only while session control is on (with a question secret, which the
        start checks require), so otherwise aiohttp answers 404. 403, 503 and 401 as the
        question route answers them, under the question secret; 400 when malformed
        (`inbound.parse_session_event`). A 204 with X-Imessage-Dropped `session` for an event
        about a session that is not switched on, or `duplicate` for a prompt already open;
        409 when the board is full or a batch would pass its cap. A prompt that opens is read
        from the session itself (`_read_gateway_prompt`): one prompt, or each question of one
        batch request. The gateway's own words go to the first handle on the allow list in one
        text, never the posted text: 202 when imsg reported `sent`, 502 with imsg's disposition
        when it did not, and then what opened leaves the board; 424 when the session's attach
        failed or showed nothing new of the event's kind that the event could be told is its
        own, with nothing texted and nothing on the board. Every other event taken is a 202.
        The log gets the event's kind alone, and for a 424 a bounded word on why.
        """
        settings = self._admit(request, as_a_question=True)
        if isinstance(settings, web.Response):
            return settings
        try:
            event = inbound.parse_session_event(await request.read())
        except inbound.MalformedMessageError as error:
            logger.warning(f"{LOG_PREFIX} refused a session event: {error}")
            return web.Response(status=400)
        board = session_board.BOARD
        try:
            if isinstance(event, inbound.PromptOpened):
                session = board.check_can_open(event.session_id, event.request_id)
                read = await self._read_gateway_prompt(board, event, session)
                if not read.prompts:
                    logger.warning(f"{LOG_PREFIX} refused a session event: no prompt to text ({read.reason})")
                    return web.Response(status=PROMPT_NOT_READ_STATUS)
                # Checked again: the board may have changed while the gateway was read. A batch
                # opens one prompt per question, or none when it would pass the cap.
                prompts = board.open_prompts(event.session_id, event.request_id, event.kind, read.prompts)
                return await self._text_prompts(settings, board, prompts)
            if isinstance(event, inbound.SessionOn):
                board.switch_on(event.session_id, event.profile, event.label, event.answers)
            elif isinstance(event, inbound.SessionOff):
                board.switch_off(event.session_id)
            else:
                board.close_prompt(event.session_id, event.request_id)
                if event.outcome:
                    session_reports.REPORTS.record(event.session_id, event.request_id, event.outcome)
        except session_board.SessionNotOnError:
            return dropped_response(DropReason.SESSION)
        except session_board.DuplicatePromptError:
            return dropped_response(DropReason.DUPLICATE)
        except session_board.BoardFullError as error:
            logger.warning(f"{LOG_PREFIX} refused a session event: {error}")
            return web.Response(status=409)
        named = inbound.session_event_name(event)
        if isinstance(event, inbound.PromptClosed) and event.outcome:
            named = f"{named} ({event.outcome})"  # a bounded word (inbound.OUTCOME_PATTERN), never the prompt's
        logger.info(f"{LOG_PREFIX} took a session event: {named}")
        return web.Response(status=202)

    @staticmethod
    async def _read_gateway_prompt(board: session_board.SessionBoard, event: inbound.PromptOpened,
                                   session: session_board.SwitchedOnSession) -> gateway_session_client.PromptRead:
        """The gateway's own copy of the prompt *event* reports, read from the session off the event loop.

        The one open prompt of the event's kind, or for a question the one batch request, that
        the board has not numbered for the session already
        (`gateway_session_client.read_new_prompt`, which waits a bounded while for the gateway
        to record it); the event's own text plays no part.
        """
        target = gateway_session_client.SessionTarget(profile=session.profile, session_id=session.session_id)
        kind = (gateway_session_client.HERMES_APPROVAL_KIND if event.kind is session_board.PromptKind.APPROVAL
                else gateway_session_client.HERMES_QUESTION_KIND)
        return await asyncio.to_thread(gateway_session_client.read_new_prompt, target, kind,
                                       board.numbered_prompt_ids(event.session_id))

    async def _text_prompts(self, settings: StartupSettings, board: session_board.SessionBoard,
                            prompts: tuple[session_board.OpenPrompt, ...]) -> web.Response:
        """Text what one event opened, in one text; when it cannot go out, take all of it off the board again."""
        session = board.session_for(prompts[0].session_id)
        label, answers = (session.label, session.answers) if session else ("", session_board.AnswerMode.CHOICES)
        text = session_text.compose_prompts_text(prompts, label, answers)
        # A command to approve must read as the session will run it, so it skips the Markdown strip.
        as_written = prompts[0].kind is session_board.PromptKind.APPROVAL
        sent = await self._send_text(settings, settings.allowed[0], text, as_written=as_written)
        if not sent.result.success:
            for prompt in prompts:
                board.forget_prompt(prompt.number)
            if isinstance(sent.refusal, imsg.UnsendableTextRefusedError):
                logger.warning(f"{LOG_PREFIX} refused a session event: its text cannot be sent")
                return web.Response(status=400)
            return web.json_response(sent.failure_body(), status=502)
        logger.info(f"{LOG_PREFIX} took a session event: prompt_opened")
        return web.Response(status=202)

    async def send(self, chat_id: str, content: str, reply_to: str | None = None,
                   metadata: dict | None = None) -> SendResult:
        """Send *content* to *chat_id* through imsg, refusing any handle off the allow list."""
        settings = self._settings
        if settings is None:
            return SendResult(success=False, error="the platform is not connected")
        return (await self._send_text(settings, chat_id, content)).result

    async def _send_text(self, settings: StartupSettings, handle: str, content: str, *,
                         as_written: bool = False) -> TextSent:
        """Send *content* to *handle* as plain text, chunked, each chunk through imsg off the event loop.

        The adapter's one way out, for a reply and the send endpoint alike. The whole text
        passes imsg's refusals before it is split (a handle off the allow list, an empty text,
        a character imsg cannot be handed), so no refusal arrives after a chunk went out; the
        first chunk that fails stops the rest. With *as_written* the Markdown strip is skipped,
        for a text composed here whose characters must arrive unchanged (a command to approve).
        """
        text = content if as_written else self.format_message(content)
        try:
            imsg.check_send(text, handle, settings.allowed)
        except imsg.SendRefusedError as error:
            logger.error(f"{LOG_PREFIX} {error}")
            return TextSent(result=SendResult(success=False, error=str(error)), refusal=error)
        disposition: str | None = None
        refusal: imsg.SendRefusedError | None = None

        async def send_one(chunk: str) -> SendResult:
            nonlocal disposition, refusal
            try:
                outcome = await asyncio.to_thread(imsg.send_message, chunk, handle, settings.allowed,
                                                  settings.imsg_path)
            except imsg.SendRefusedError as error:
                logger.error(f"{LOG_PREFIX} {error}")
                refusal = error
                return SendResult(success=False, error=str(error))
            if outcome.delivered:
                return SendResult(success=True)
            logger.error(f"{LOG_PREFIX} imsg did not send: {outcome.disposition}")
            disposition = outcome.disposition
            return SendResult(success=False, error=f"imsg did not send: {outcome.disposition}")

        chunks = self.truncate_message(text, self.MAX_MESSAGE_LENGTH)
        result = await send_chunks(chunks, send_one)
        return TextSent(result=result, disposition=disposition, refusal=refusal)

    async def get_chat_info(self, chat_id: str) -> dict:
        """iMessage chats here are one person's direct thread."""
        return {"name": "iMessage", "type": "dm", "chat_id": chat_id}

    def format_message(self, content: str) -> str:
        """Plain text: Messages shows Markdown as literal characters."""
        return strip_markdown(content)
