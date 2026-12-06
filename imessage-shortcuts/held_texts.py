"""The text each sender sent last, held so the household forward posts Zack's words.

The model decides only whether to forward. What the forward posts is the text as the
listener took it (household-assistant ADR 0077: "`text` is his text as he wrote it"), never
the model's copy, which once turned `my todo ...` into `todo ...` and put a private to-do on
the shared list (Issue #32).

The gateway binds each turn's message id (`HERMES_SESSION_MESSAGE_ID`, the id the adapter
gives the text's event), so a turn finds its own text by that id. Only each sender's latest
text is held: a turn whose text is no longer the latest finds nothing, and the forward
refuses. Hermes can fold a later text into a running turn, or run it as a follow-up turn that
keeps the first text's id, and then the turn's id no longer names one text.
"""

from __future__ import annotations

import threading


class LatestTexts:
    """Each sender's latest text and its message id. The listener writes; tool threads read."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: dict[str, tuple[str, str]] = {}  # sender -> (message id, text)

    def clear(self) -> None:
        """Forget every held text."""
        with self._lock:
            self._latest.clear()

    def hold(self, sender: str, message_id: str, text: str) -> None:
        """Hold *text* as *sender*'s latest, under the message id its turn is bound with."""
        with self._lock:
            self._latest[sender] = (message_id, text)

    def text_for(self, message_id: str) -> str | None:
        """The held text whose message id is *message_id*, or None: never another text in its place."""
        if not message_id:
            return None
        with self._lock:
            for held_id, text in self._latest.values():
                if held_id == message_id:
                    return text
        return None


# One per process: the adapter and the tool are two entry points of the same plugin package.
LATEST_TEXTS = LatestTexts()
