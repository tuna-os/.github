#!/usr/bin/env python3
"""Tests for hive_pick's queue selection helpers."""

import contextlib
import io
import sys
import unittest
from unittest.mock import patch

import hive_pick


class HivePickTests(unittest.TestCase):
    def test_classify_accepts_actionable_items_and_rejects_others(self):
        accepted = [
            {"repo": "tuna-os/TunaOS", "number": 1, "title": "Fix issue", "labels": ["bug"]},
            {"repo": "tuna-os/docs", "number": 2, "title": "[quality] Improve docs"},
        ]
        rejected = [
            (
                {"repo": "someone/other", "number": 3, "title": "Fix issue", "labels": ["bug"]},
                "out of contributor repo scope",
            ),
            (
                {
                    "repo": "tuna-os/TunaOS",
                    "number": 4,
                    "title": "Weekly boot report: status",
                    "labels": ["bug"],
                },
                "recurring bot status report, not a task",
            ),
            (
                {
                    "repo": "tuna-os/TunaOS",
                    "number": 5,
                    "title": "Talk to the community",
                    "labels": ["outreach"],
                },
                "needs a human (outreach/roadmap judgement)",
            ),
        ]

        for item in accepted:
            with self.subTest(item=item):
                self.assertEqual(hive_pick.classify(item), (True, ""))
        for item, reason in rejected:
            with self.subTest(item=item):
                self.assertEqual(hive_pick.classify(item), (False, reason))

    def test_rank_is_deterministic_and_orders_by_priority_then_issue_key(self):
        items = [
            {"repo": "tuna-os/docs", "number": 9, "title": "Guide", "labels": ["documentation"]},
            {"repo": "tuna-os/TunaOS", "number": 8, "title": "Fix", "labels": ["bug"]},
            {
                "repo": "tuna-os/TunaOS",
                "number": 2,
                "title": "Starter",
                "labels": ["good first issue"],
            },
            {"repo": "tuna-os/bootc-installer", "number": 4, "title": "CI", "labels": ["ci"]},
        ]
        expected = [items[2], items[1], items[3], items[0]]

        self.assertEqual(sorted(items, key=hive_pick.rank), expected)
        self.assertEqual(sorted(reversed(items), key=hive_pick.rank), expected)

    def test_in_flight_handles_empty_and_malformed_payloads(self):
        malformed = {
            "clankers": [
                None,
                "not-an-object",
                {"current_task": "not-an-object"},
                {"current_task": {"repo": None, "number": 6}},
                {"current_task": {"repo": "tuna-os/docs", "number": None}},
            ],
            "work": [None, "not-an-object", {"repo": None, "number": 7}],
        }

        self.assertEqual(hive_pick.in_flight({}), set())
        self.assertEqual(hive_pick.in_flight(None), set())
        self.assertEqual(hive_pick.in_flight(malformed), set())
        self.assertEqual(
            hive_pick.in_flight(
                {
                    "clankers": [{"current_task": {"repo": "tuna-os/TunaOS", "number": 8}}],
                    "work": [{"repo": "tuna-os/docs", "number": 9}],
                }
            ),
            {"tunaos#8", "docs#9"},
        )

    def test_ready_set_handles_empty_and_malformed_payloads(self):
        malformed = {
            "groups": [
                None,
                "not-an-object",
                {"level": "ready", "issues": [None, "not-an-object", {"repo": None, "number": 3}]},
                {"level": "implementing", "issues": [{"repo": "tuna-os/docs", "number": 4}]},
            ]
        }

        self.assertEqual(hive_pick.ready_set({}), set())
        self.assertEqual(hive_pick.ready_set(None), set())
        self.assertEqual(hive_pick.ready_set(malformed), set())
        self.assertEqual(
            hive_pick.ready_set(
                {
                    "groups": [
                        {"level": "ready", "issues": [{"repo": "tuna-os/TunaOS", "number": 5}]}
                    ]
                }
            ),
            {"tunaos#5"},
        )

    def test_issue_and_repo_keys_normalize_case_and_full_names(self):
        self.assertEqual(hive_pick.repo_key("tuna-os/TunaOS"), "tunaos")
        self.assertEqual(hive_pick.repo_key("Docs"), "docs")
        self.assertEqual(hive_pick.issue_key("tuna-os/TunaOS", 42), "tunaos#42")

    def test_main_uses_mocked_fetch_without_network(self):
        responses = [
            {"queue": [{"repo": "tuna-os/docs", "number": 12, "title": "Docs", "labels": ["bug"]}]},
            {"clankers": []},
            {"groups": [{"level": "ready", "issues": [{"repo": "tuna-os/docs", "number": 12}]}]},
        ]
        output = io.StringIO()
        with patch.object(hive_pick, "fetch", side_effect=responses) as fetch:
            with patch.object(sys, "argv", ["hive_pick.py", "--json"]):
                with contextlib.redirect_stdout(output):
                    self.assertEqual(hive_pick.main(), 0)

        self.assertEqual(fetch.call_count, 3)
        self.assertIn("tuna-os/docs", output.getvalue())


if __name__ == "__main__":
    unittest.main()
