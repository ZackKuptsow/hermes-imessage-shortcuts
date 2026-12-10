"""The session's report of how a prompt's wait ended, kept for a reply that waits on it.

The unit is the bounded store; the route test posts `prompt_closed` to the listener over real
HTTP on the loopback address, under Hermes's own interpreter, with the gateway stood in for.
"""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from support import plugin_module
from test_session_route import REQUEST_ID, SESSION_ID, SessionHarness, prompt_closed, session_on

session_reports = plugin_module("session_reports")


class PromptReportsTest(unittest.TestCase):
    def setUp(self):
        self.reports = session_reports.PromptReports()

    def test_a_report_is_kept_under_its_session_and_request(self):
        self.reports.record("local-one", "request-a", "deny")
        self.assertEqual(self.reports.report_for("local-one", "request-a"), "deny")
        self.assertIsNone(self.reports.report_for("local-one", "request-b"))
        self.assertIsNone(self.reports.report_for("local-two", "request-a"))

    def test_the_store_is_bounded_and_drops_the_oldest(self):
        self.assertEqual(session_reports.MAXIMUM_REPORTS, 64)
        for index in range(65):
            self.reports.record("local-one", f"request-{index}", "submitted")
        self.assertIsNone(self.reports.report_for("local-one", "request-0"))
        self.assertEqual(self.reports.report_for("local-one", "request-1"), "submitted")
        self.assertEqual(self.reports.report_for("local-one", "request-64"), "submitted")
        self.assertEqual(len(self.reports), 64)

    def test_a_wait_returns_the_report_as_soon_as_it_comes(self):
        async def scenario():
            asyncio.get_running_loop().call_later(0.05, self.reports.record, "local-one", "request-a", "once")
            started = asyncio.get_running_loop().time()
            report = await self.reports.wait_for("local-one", "request-a", seconds=5.0, poll_seconds=0.01)
            return report, asyncio.get_running_loop().time() - started
        report, waited = asyncio.run(scenario())
        self.assertEqual(report, "once")
        self.assertLess(waited, 1.0)

    def test_a_wait_is_bounded_and_then_gives_none(self):
        async def scenario():
            started = asyncio.get_running_loop().time()
            report = await self.reports.wait_for("local-one", "request-a", seconds=0.1, poll_seconds=0.01)
            return report, asyncio.get_running_loop().time() - started
        report, waited = asyncio.run(scenario())
        self.assertIsNone(report)
        self.assertGreaterEqual(waited, 0.1)
        self.assertLess(waited, 1.0)

    def test_a_report_already_kept_is_returned_without_waiting(self):
        self.reports.record("local-one", "request-a", "timeout")
        self.assertEqual(asyncio.run(self.reports.wait_for("local-one", "request-a", seconds=0.0, poll_seconds=0.01)),
                         "timeout")


class PromptClosedRouteTest(SessionHarness):
    def setUp(self):
        super().setUp()
        self.reports = session_reports.PromptReports()
        reports_patch = mock.patch.object(session_reports, "REPORTS", self.reports)
        reports_patch.start()
        self.addCleanup(reports_patch.stop)

    async def test_a_prompt_closed_with_an_outcome_is_kept_for_its_prompt(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual((await self.event({**prompt_closed(), "outcome": "submitted"}))[:2], (202, None))
        self.assertEqual(self.reports.report_for(SESSION_ID, REQUEST_ID), "submitted")
        self.assertEqual(self.board.prompts_of(SESSION_ID), ())

    async def test_a_prompt_closed_without_an_outcome_is_taken_as_before_and_keeps_nothing(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        self.assertEqual((await self.event(prompt_closed()))[:2], (202, None))
        self.assertEqual((len(self.reports), self.board.prompts_of(SESSION_ID)), (0, ()))

    async def test_a_malformed_outcome_is_a_400_that_changes_nothing(self):
        await self.start_adapter()
        await self.event(session_on())
        await self.prompt_opens()
        for value in ("Deny", "", "a" * 41, 7, None):
            with self.subTest(value=value):
                self.assertEqual((await self.event({**prompt_closed(), "outcome": value}))[0], 400)
        self.assertEqual((len(self.reports), len(self.board.prompts_of(SESSION_ID))), (0, 1))

    async def test_an_outcome_for_a_session_not_switched_on_is_dropped_and_not_kept(self):
        await self.start_adapter()
        status, dropped, _ = await self.event({**prompt_closed(), "outcome": "once"})
        self.assertEqual((status, dropped, len(self.reports)), (204, "session", 0))


if __name__ == "__main__":
    unittest.main()
