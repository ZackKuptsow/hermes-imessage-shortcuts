"""Stand-ins for a session command's gateway calls, shared by the session-command suites.

`RecordingCalls` stands in for the gateway client's two blocking entry points, `act` and
`look`: it records each call in order, answers from scripted queues (the last answer repeats),
and can run a step after an act (a report arriving, as the session's `prompt_closed` would).
"""

from __future__ import annotations

from collections.abc import Callable

from support import plugin_module

client_module = plugin_module("gateway_session_client")
session_confirm = plugin_module("session_confirm")

TAKEN = client_module.ActionResult(client_module.Outcome.TAKEN, answer="resolved")
# A look that no longer lists any prompt: the session agrees an answer landed.
PROMPT_GONE = client_module.SessionLook(reached=True, running=False)
# No pause and no wait: every bounded wait ends at once in a unit test.
FAST = session_confirm.Timing(attempt_pauses=(0, 0), report_wait_seconds=0.0, report_poll_seconds=0.0)


class RecordingCalls:
    """Records every act and look in one ordered log; answers each from its queue, the last answer repeating."""

    def __init__(self, results: list | None = None, looks: list | None = None):
        self.log: list[tuple] = []
        self.results: list = list(results or [TAKEN])
        self.looks: list = list(looks or [PROMPT_GONE])
        self.after_act: Callable[[object, object], None] | None = None

    @property
    def calls(self) -> list[tuple[object, object]]:
        """Each act's (target, action), in order."""
        return [(entry[1], entry[2]) for entry in self.log if entry[0] == "act"]

    @calls.setter
    def calls(self, value: list) -> None:
        if value:
            raise ValueError("only clearing is supported")
        self.log = [entry for entry in self.log if entry[0] != "act"]

    @property
    def result(self):
        return self.results[0]

    @result.setter
    def result(self, value) -> None:
        self.results = [value]

    def methods(self) -> list[str]:
        """The log's kinds of call, in order: `act` and `look`."""
        return [entry[0] for entry in self.log]

    @staticmethod
    def next_of(queue: list):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def act(self, target, action):
        self.log.append(("act", target, action))
        result = self.next_of(self.results)
        if self.after_act is not None:
            self.after_act(target, action)
        if isinstance(result, BaseException):
            raise result
        return result

    def look(self, target):
        self.log.append(("look", target))
        return self.next_of(self.looks)

    def session_calls(self):
        """The two entry points as session_control takes them."""
        return session_confirm.SessionCalls(act=self.act, look=self.look)
