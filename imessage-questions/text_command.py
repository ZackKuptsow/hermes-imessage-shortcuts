"""`/text`: switch the session it is typed in on or off for texts, or say which it is.

Typed in a session at the Mac, never by text: the texting profile does not run this plugin,
and a text's slash command other than its five reaches its model as words. `/text on` tells
the listener and switches the session on only when the listener took it; `/text off` switches
it off whatever the listener answers. A reply names the state and the listener's status, and
nothing else: never the session, its label or the secret.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from http import HTTPStatus

from . import listener_client
from .session_events import session_off, session_on
from .settings import AskingSettings, SettingsRefusedError
from .switched_on import SwitchedOnSessions

ARGUMENT_OFF = "off"
ARGUMENT_ON = "on"
ARGUMENT_STATE = ""
LOG_PREFIX = "[imessage_questions]"
# Hermes's platform value for a session its gateway hosts: the CLI, the TUI and Desktop. The
# listener attaches to a session through that gateway, so no other session is switched on.
PLATFORM_AT_THE_MAC = "local"

REPLY_NO_SESSION = "Texts stay off: Hermes did not say which session this is."
REPLY_NOT_AT_THE_MAC = "Texts stay off: only a session at the Mac (CLI, TUI or Desktop) can be switched on."
REPLY_OFF = "Texts are off for this session."
REPLY_OFF_ANSWERED = "Texts are off for this session (the listener answered {status})."
REPLY_OFF_NOT_TOLD = ("Texts are off for this session (the listener was not told: this profile's "
                      "imessage-questions settings were refused).")
REPLY_OFF_UNREACHABLE = "Texts are off for this session (the listener could not be reached)."
REPLY_ON = "Texts are on for this session."
REPLY_STAYS_OFF_ANSWERED = "Texts stay off for this session: the listener answered {status}."
REPLY_STAYS_OFF_CONTROL_OFF = ("Texts stay off for this session: session control is off in the texting profile "
                               "(the listener answered 404).")
REPLY_STAYS_OFF_SETTINGS = ("Texts stay off for this session: this profile's imessage-questions settings were "
                            "refused, and the log says why.")
REPLY_STAYS_OFF_UNREACHABLE = "Texts stay off for this session: the listener could not be reached."
REPLY_USAGE = "Type /text on, /text off, or /text alone for this session's state."

logger = logging.getLogger(__name__)


class TextCommand:
    """The handler Hermes calls for `/text`, with the session it was typed in."""

    def __init__(self, *, switched_on: SwitchedOnSessions, read_settings: Callable[[], AskingSettings],
                 session_label: Callable[[], str], profile_name: Callable[[], str],
                 post_event: Callable[[AskingSettings, dict[str, str]], int] = listener_client.post_session_event):
        """Take the collaborators Hermes supplies at registration.

        Args:
            switched_on: the sessions switched on, shared with the hooks.
            read_settings: the settings as saved now; raises SettingsRefusedError.
            session_label: a label for the session the command runs for, "" when it has none.
            profile_name: the name of the Hermes profile that runs the session.
            post_event: posts one session event and returns the listener's status; raises
                ListenerUnreachableError.
        """
        self._post_event = post_event
        self._profile_name = profile_name
        self._read_settings = read_settings
        self._session_label = session_label
        self._switched_on = switched_on

    def handle(self, raw_args: str, *, session_id: str = "", platform: str = "") -> str:
        """Run `/text <raw_args>` for the session *session_id*, and return the one line to show."""
        argument = raw_args.strip().lower()
        if argument == ARGUMENT_STATE:
            return REPLY_ON if self._switched_on.settings_for(session_id) is not None else REPLY_OFF
        if argument not in (ARGUMENT_ON, ARGUMENT_OFF):
            return REPLY_USAGE
        if not session_id:
            return REPLY_NO_SESSION
        if argument == ARGUMENT_OFF:
            return self._switch_off(session_id)
        return self._switch_on(session_id, platform)

    def _switch_on(self, session_id: str, platform: str) -> str:
        """Tell the listener, and switch the session on only if it answered 202."""
        if platform != PLATFORM_AT_THE_MAC:
            return REPLY_NOT_AT_THE_MAC
        self._switched_on.switch_off(session_id)  # anything but a 202 below leaves it off
        try:
            settings = self._read_settings()
        except SettingsRefusedError as error:
            logger.error(f"{LOG_PREFIX} a session was not switched on: {error}")
            return REPLY_STAYS_OFF_SETTINGS
        label = self._session_label() or platform
        try:
            status = self._post_event(settings, session_on(session_id, self._profile_name(), label))
        except listener_client.ListenerUnreachableError as error:
            logger.warning(f"{LOG_PREFIX} a session was not switched on: {error}")
            return REPLY_STAYS_OFF_UNREACHABLE
        if status != HTTPStatus.ACCEPTED:
            logger.warning(f"{LOG_PREFIX} a session was not switched on: the listener answered {status}")
            if status == HTTPStatus.NOT_FOUND:
                return REPLY_STAYS_OFF_CONTROL_OFF
            return REPLY_STAYS_OFF_ANSWERED.format(status=status)
        self._switched_on.switch_on(session_id, settings)
        logger.info(f"{LOG_PREFIX} a session was switched on for texts")
        return REPLY_ON

    def _switch_off(self, session_id: str) -> str:
        """Switch the session off first, then tell the listener that held it (or the saved one)."""
        settings = self._switched_on.switch_off(session_id)
        if settings is None:
            try:
                settings = self._read_settings()
            except SettingsRefusedError as error:
                logger.error(f"{LOG_PREFIX} the listener was not told a session was switched off: {error}")
                return REPLY_OFF_NOT_TOLD
        try:
            status = self._post_event(settings, session_off(session_id))
        except listener_client.ListenerUnreachableError as error:
            logger.warning(f"{LOG_PREFIX} a session was switched off, and {error}")
            return REPLY_OFF_UNREACHABLE
        logger.info(f"{LOG_PREFIX} a session was switched off for texts; the listener answered {status}")
        return REPLY_OFF_ANSWERED.format(status=status)
