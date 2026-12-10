"""The session's own report of how a prompt's wait ended, kept for a reply that waits on it.

Hermes fires `on_human_input_resolved` once when a wait on a person ends, with an `outcome`
(`tools/human_input_hooks.py`; `approval/human_input_hooks.py` at v0.23.6), and the asking
plugin adds that word to the `prompt_closed` event it posts. The listener keeps the word here,
under the session's id and the poster's request id, so a session command that has just acted
on that prompt can read how the wait ended (`session_confirm`). A report alone never makes a
reply say an action happened: Hermes's own answer to the action call is needed beside it.

It is bounded: at most MAXIMUM_REPORTS, past which the oldest is dropped (a reply reads its
report within seconds of acting, and request ids are never reused). It lives in memory, one
per process like the board, and the listener touches it from the gateway's event loop alone,
so it holds no lock.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict

MAXIMUM_REPORTS = 64


class PromptReports:
    """The outcome words the asking plugin posted, by session id and request id, oldest dropped first."""

    def __init__(self) -> None:
        self._reports: OrderedDict[tuple[str, str], str] = OrderedDict()

    def __len__(self) -> int:
        return len(self._reports)

    def record(self, session_id: str, request_id: str, outcome: str) -> None:
        """Keep *outcome* for the prompt, dropping the oldest report past MAXIMUM_REPORTS."""
        key = (session_id, request_id)
        self._reports.pop(key, None)
        self._reports[key] = outcome
        while len(self._reports) > MAXIMUM_REPORTS:
            self._reports.popitem(last=False)

    def report_for(self, session_id: str, request_id: str) -> str | None:
        """The outcome kept for the prompt, or None."""
        return self._reports.get((session_id, request_id))

    async def wait_for(self, session_id: str, request_id: str, *, seconds: float, poll_seconds: float) -> str | None:
        """The prompt's outcome, waiting at most *seconds* for it to come; None when it has not."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while True:
            report = self.report_for(session_id, request_id)
            if report is not None or loop.time() >= deadline:
                return report
            await asyncio.sleep(poll_seconds)


# One per process, as the board is: the listener and the session commands read it through the module.
REPORTS = PromptReports()
