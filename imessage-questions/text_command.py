"""`/text`: switch the session it is typed in on or off for texts, or say which it is.

Typed in a session at the Mac, never by text: the texting profile does not run this plugin,
and a text's slash command other than its five reaches its model as words. `/text on` tells
the listener and switches the session on only when the listener took it, for choices only: a
text may pick one of a question's choices and send no words. `/text on words` does the same
and lets a text answer in words too. Either typed again replaces the other; one typed again
that the listener does not take also posts `session_off`, so the listener drops the session
rather than keep its earlier mode. `/text off` switches the session off whatever the listener
answers. A reply names the state and the listener's status, and nothing else: never the
session, its label or the secret.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from http import HTTPStatus

from . import listener_client
from .session_events import ANSWERS_CHOICES, ANSWERS_WORDS, session_off, session_on
from .settings import AskingSettings, SettingsRefusedError
from .switched_on import SwitchedOnSessions

ARGUMENT_OFF = "off"
# What follows `/text`, word by word, -> the answer mode it switches the session on with.
ARGUMENTS_ON = {("on",): ANSWERS_CHOICES, ("on", "words"): ANSWERS_WORDS}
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
REPLY_ON = {
    ANSWERS_CHOICES: "Texts are on for this session: a text can pick one of a question's choices, never send words.",
    ANSWERS_WORDS: "Texts are on for this session: a text can pick one of a question's choices or answer in words.",
}
REPLY_STAYS_OFF_ANSWERED = "Texts stay off for this session: the listener answered {status}."
REPLY_STAYS_OFF_CONTROL_OFF = ("Texts stay off for this session: session control is off in the texting profile "
                               "(the listener answered 404).")
REPLY_STAYS_OFF_SETTINGS = ("Texts stay off for this session: this profile's imessage-questions settings were "
                            "refused, and the log says why.")
REPLY_STAYS_OFF_UNREACHABLE = "Texts stay off for this session: the listener could not be reached."
REPLY_USAGE = ("Type /text on (a text picks a choice), /text on words (or answers in words), /text off, or /text alone "
               "for this session's state.")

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
        words = tuple(raw_args.lower().split())
        if not words:
            answers = self._switched_on.answers_for(session_id)
            return REPLY_ON[answers] if answers is not None else REPLY_OFF
        if words != (ARGUMENT_OFF,) and words not in ARGUMENTS_ON:
            return REPLY_USAGE
        if not session_id:
            return REPLY_NO_SESSION
        if words == (ARGUMENT_OFF,):
            return self._switch_off(session_id)
        return self._switch_on(session_id, platform, ARGUMENTS_ON[words])

    def _switch_on(self, session_id: str, platform: str, answers: str) -> str:
        """Tell the listener the session and its answer mode, and switch it on only if it answered 202.

        A session already on that is not switched on again is also posted `session_off`, as
        `/text off` posts it and to the listener it was switched on with, so a listener that
        kept its earlier mode (words, after a narrowing it did not take) drops the session.
        The reply stays the one for the switch that failed.
        """
        if platform != PLATFORM_AT_THE_MAC:
            return REPLY_NOT_AT_THE_MAC
        held = self._switched_on.switch_off(session_id)  # anything but a 202 below leaves it off
        reply = self._post_session_on(session_id, platform, answers)
        if held is not None and self._switched_on.settings_for(session_id) is None:
            self._tell_switched_off(session_id, held)
        return reply

    def _post_session_on(self, session_id: str, platform: str, answers: str) -> str:
        """Post `session_on` with the saved settings, switch the session on if the listener took it; the reply."""
        try:
            settings = self._read_settings()
        except SettingsRefusedError as error:
            logger.error(f"{LOG_PREFIX} a session was not switched on: {error}")
            return REPLY_STAYS_OFF_SETTINGS
        label = self._session_label() or platform
        try:
            status = self._post_event(settings, session_on(session_id, self._profile_name(), label, answers))
        except listener_client.ListenerUnreachableError as error:
            logger.warning(f"{LOG_PREFIX} a session was not switched on: {error}")
            return REPLY_STAYS_OFF_UNREACHABLE
        if status != HTTPStatus.ACCEPTED:
            logger.warning(f"{LOG_PREFIX} a session was not switched on: the listener answered {status}")
            if status == HTTPStatus.NOT_FOUND:
                return REPLY_STAYS_OFF_CONTROL_OFF
            return REPLY_STAYS_OFF_ANSWERED.format(status=status)
        self._switched_on.switch_on(session_id, settings, answers)
        logger.info(f"{LOG_PREFIX} a session was switched on for texts ({answers})")
        return REPLY_ON[answers]

    def _switch_off(self, session_id: str) -> str:
        """Switch the session off first, then tell the listener that held it (or the saved one)."""
        settings = self._switched_on.switch_off(session_id)
        if settings is None:
            try:
                settings = self._read_settings()
            except SettingsRefusedError as error:
                logger.error(f"{LOG_PREFIX} the listener was not told a session was switched off: {error}")
                return REPLY_OFF_NOT_TOLD
        return self._tell_switched_off(session_id, settings)

    def _tell_switched_off(self, session_id: str, settings: AskingSettings) -> str:
        """Post `session_off` to the listener *settings* name, best effort; the reply for `/text off`."""
        try:
            status = self._post_event(settings, session_off(session_id))
        except listener_client.ListenerUnreachableError as error:
            logger.warning(f"{LOG_PREFIX} a session was switched off, and {error}")
            return REPLY_OFF_UNREACHABLE
        logger.info(f"{LOG_PREFIX} a session was switched off for texts; the listener answered {status}")
        return REPLY_OFF_ANSWERED.format(status=status)
