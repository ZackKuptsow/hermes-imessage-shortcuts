"""The sessions switched on for texts, in memory, each with the settings it was switched on with.

`/text on` puts a session here only once the listener took it; `/text off`, the session's
end and the plugin's unload take it out. The settings are kept so that every later event of
that session reaches the listener that holds it, whatever profile scope a hook runs in.
"""

from __future__ import annotations

import threading

from .settings import AskingSettings


class SwitchedOnSessions:
    """The switched-on sessions by the session id Hermes gives them; safe across threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions: dict[str, AskingSettings] = {}

    def switch_on(self, session_id: str, settings: AskingSettings) -> None:
        """Switch one session on; an empty id names no session and is ignored."""
        if not session_id:
            return
        with self._lock:
            self._sessions[session_id] = settings

    def settings_for(self, session_id: str) -> AskingSettings | None:
        """The settings a switched-on session was switched on with, or None when it is off."""
        with self._lock:
            return self._sessions.get(session_id)

    def switch_off(self, session_id: str) -> AskingSettings | None:
        """Switch one session off, returning its settings if it was on."""
        with self._lock:
            return self._sessions.pop(session_id, None)

    def switch_off_all(self) -> list[tuple[str, AskingSettings]]:
        """Switch every session off, returning each one that was on with its settings."""
        with self._lock:
            sessions = list(self._sessions.items())
            self._sessions.clear()
        return sessions
