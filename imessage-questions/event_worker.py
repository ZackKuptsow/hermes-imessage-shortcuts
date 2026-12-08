"""One worker thread that runs the session-event posts, in the order they were handed over.

The listener answers a prompt only once imsg has sent its text, which can take a minute or
more. Hermes fires the human-input hooks on the agent's own thread, so a post made there
would hold the agent; the hooks hand each post to this worker instead, as the delayed
question is posted from its timer. One worker keeps the order: a prompt's close always
follows its open.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable

LOG_PREFIX = "[imessage_questions]"
WORKER_NAME = "imessage-questions-events"

logger = logging.getLogger(__name__)


class SerialWorker:
    """Runs each job handed to it on one daemon thread, first in, first out."""

    def __init__(self):
        self._jobs: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, job: Callable[[], None]) -> None:
        """Queue *job* behind the others and return at once."""
        self._jobs.put(job)
        with self._lock:
            if self._thread is None:
                # A daemon: a post still waiting on the listener never holds Hermes open at exit.
                self._thread = threading.Thread(target=self._run, name=WORKER_NAME, daemon=True)
                self._thread.start()

    def _run(self) -> None:
        """Run the jobs as they come; a job that raises is logged by its type alone, and the next one runs."""
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception as error:  # noqa: BLE001 -- one failed post must not stop the ones behind it
                logger.error(f"{LOG_PREFIX} a session event was not posted ({type(error).__name__})")
