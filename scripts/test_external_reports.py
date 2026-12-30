#!/usr/bin/env python3
"""Self-tests for external-reports.py. No network: `gh` is replaced."""

import contextlib
import importlib.util
import io
import os
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("reports", os.path.join(HERE, "external-reports.py"))
reports = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reports)


def issue(login, association="NONE", state="open", kind="User", number=1):
    return {
        "user": {"login": login, "type": kind},
        "author_association": association,
        "state": state,
        "node_id": f"I_{number}",
        "number": number,
        "title": "secret title",
        "repository_url": "https://api.github.com/repos/tuna-os/private-repo",
    }


class FakeGh:
    def __init__(self, items, projects=(), board=()):
        self.items, self.projects, self.board = items, list(projects), list(board)
        self.mutations = []

    def __call__(self, args, payload=None):
        if args[0].startswith("orgs/"):
            return [{"login": "Teammate"}]
        if "search/issues" in args:
            return {"total_count": len(self.items), "items": self.items}
        query, variables = payload["query"], payload["variables"]
        if "createProjectV2(" in query:
            self.mutations.append(("create", variables["title"]))
            return {"data": {"createProjectV2": {"projectV2": project(2, variables["title"])}}}
        if "projectsV2(" in query:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.projects}
            return {"data": {"organization": {"id": "O", "projectsV2": page}}}
        if "addProjectV2ItemById" in query:
            self.mutations.append(("add", variables["content"]))
            return {"data": {"addProjectV2ItemById": {"item": {"id": "new"}}}}
        if "updateProjectV2ItemFieldValue" in query:
            self.mutations.append(("status", variables["item"], variables["option"]))
            return {"data": {}}
        field = {"id": "F", "options": [{"id": "t", "name": "Todo"}, {"id": "d", "name": "Done"}]}
        page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.board}
        return {"data": {"node": {"field": field, "items": page}}}


def project(number, title):
    return {"id": f"P{number}", "number": number, "title": title, "url": "u", "closed": False}


def run(fake, *argv):
    out = io.StringIO()
    with mock.patch.object(reports, "gh", fake), mock.patch.object(reports.time, "sleep"):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = reports.main(list(argv))
    return code, out.getvalue()


class ExternalReports(unittest.TestCase):
    def test_insiders_and_bots_are_not_external(self):
        internal = {*reports.ALWAYS_INTERNAL, "teammate"}
        self.assertTrue(reports.is_external(issue("stranger"), internal))
        self.assertTrue(reports.is_external(issue("past", "CONTRIBUTOR"), internal))
        for item in (
            issue("Hanthor"),
            issue("castrojo", "CONTRIBUTOR"),
            issue("teammate"),
            issue("helper", "COLLABORATOR"),
            issue("x", "MEMBER"),
            issue("renovate[bot]", kind="Bot"),
        ):
            self.assertFalse(reports.is_external(item, internal), item["user"]["login"])

    def test_adds_only_what_is_missing_and_marks_closed_done(self):
        fake = FakeGh(
            [issue("a", number=1), issue("b", state="closed", number=2), issue("c", number=3)],
            projects=[project(1, "External reports")],
            board=[{"id": "old", "content": {"id": "I_3"}, "fieldValueByName": None}],
        )
        code, _ = run(fake)
        self.assertEqual(code, 0)
        self.assertEqual(
            fake.mutations,
            [("add", "I_1"), ("status", "new", "t"), ("add", "I_2"), ("status", "new", "d")],
        )

    def test_keeps_a_status_a_person_chose(self):
        board = [{"id": "old", "content": {"id": "I_1"},
                  "fieldValueByName": {"name": "In Progress"}}]
        fake = FakeGh([issue("a", state="closed")], [project(1, "External reports")], board)
        run(fake)
        self.assertEqual(fake.mutations, [])

    def test_creates_only_when_asked(self):
        fake = FakeGh([issue("a")])
        code, out = run(fake)
        self.assertEqual((code, fake.mutations), (0, []))
        self.assertIn("run once with --create", out)
        run(fake, "--create")
        self.assertEqual(fake.mutations[0], ("create", "External reports"))

    def test_does_not_create_beside_a_similar_project(self):
        fake = FakeGh([issue("a")], projects=[project(4, "Outside reports")])
        code, _ = run(fake, "--create")
        self.assertEqual((code, fake.mutations), (1, []))

    def test_a_normal_run_prints_no_names_or_titles(self):
        fake = FakeGh([issue("stranger")], projects=[project(1, "External reports")])
        _, out = run(fake)
        for private in ("private-repo", "secret title", "stranger"):
            self.assertNotIn(private, out)


if __name__ == "__main__":
    unittest.main()
