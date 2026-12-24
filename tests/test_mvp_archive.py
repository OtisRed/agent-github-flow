import copy
from unittest.mock import patch
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.archive.policy import ARCHIVE_MUTATION, archive_candidates, archive_one
from agf.archive.policy import ArchiveProgress
from mvp_errors import GitHubRequestError
from agf.issues.decision import STATUSES
from mvp_github import GitHub, PROJECT_QUERY, UNARCHIVE_MUTATION


NOW = datetime(2026, 11, 15, tzinfo=timezone.utc)


class FakeGitHub:
    _read_project_card = GitHub._read_project_card
    _rest_status = staticmethod(GitHub._rest_status)

    def _project_status_field_id(self, field):
        return 23
    owner = "Owner"
    repository = "Project"
    project_owner = "Owner"
    project_number = 3
    project_token = "pat"

    def __init__(self):
        self.item = {"id": 1, "project_url": "project", "node_id": "item1", "content_type": "Issue", "archived_at": None,
                     "content": {"node_id": "issue1", "number": 7,
                                 "repository_url": "https://api.github.com/repos/Owner/Project",
                                 "state": "closed", "closed_at": "2026-11-01T00:00:00Z"}}
        self.issue = {"number": 7, "node_id": "issue1", "state": "closed",
                      "closed_at": "2026-11-01T00:00:00Z"}
        self.status = "done"
        self.writes = []
        self.reopen_on_archive = False
        self.reclose_on_archive = False

    def app_token(self):
        return "app"

    def _project_items(self):
        return [copy.deepcopy(self.item)]

    def _batch_done_items(self):
        return {"item1"} if self.status == "done" else set()

    def transport(self, path, token, *, body=None):
        if path == "/repos/Owner/Project/issues/7" and token == "app":
            return copy.deepcopy(self.issue), None
        if path == "/users/Owner/projectsV2/3/items/1" and token == "pat":
            return copy.deepcopy(self.item), None
        raise AssertionError(path)

    def _graphql(self, query, variables):
        if query == PROJECT_QUERY:
            field = {"id": "field", "name": "Status", "dataType": "SINGLE_SELECT",
                     "options": [{"name": name, "id": name} for name in sorted(STATUSES)]}
            value = None if self.status is None else {"name": self.status, "optionId": self.status,
                                                      "field": {"id": "field"}}
            return {"user": {"projectV2": {"id": "project1"}}, "node": {"id": "item1",
                    "isArchived": self.item["archived_at"] is not None,
                    "project": {"id": "project1", "statusField": field}, "status": value}}
        if query == ARCHIVE_MUTATION:
            self.writes.append("archive")
            self.item["archived_at"] = "2026-11-15T00:00:00Z"
            if self.reopen_on_archive:
                self.issue["state"] = "open"
            if self.reclose_on_archive:
                self.issue["closed_at"] = "2026-11-15T00:00:00Z"
            return {"archiveProjectV2Item": {"item": {"id": "item1"}}}
        if query == UNARCHIVE_MUTATION:
            self.writes.append("unarchive")
            self.item["archived_at"] = None
            return {"unarchiveProjectV2Item": {"item": {"id": "item1"}}}
        raise AssertionError(query)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.github = FakeGitHub()
        self.candidate = (7, 1, "item1")

    def test_missing_graphql_status_needs_matching_rest_identity(self):
        self.github.status = None
        original = self.github.transport
        def transport(path, token, **kwargs):
            if path.endswith("?fields=23"):
                self.assertEqual(token, "pat")
                return dict(self.github.item, node_id=node, fields=[{
                    "id": 23, "name": "Status", "data_type": "single_select",
                    "value": {"name": {"raw": "done"}, "id": "done"}}]), None
            return original(path, token, **kwargs)
        self.github.transport = transport
        node = "item1"
        self.assertEqual(archive_one(self.github, self.candidate, NOW, dry_run=True), "eligible")
        node = "swapped"
        with self.assertRaises(ValueError):
            archive_one(self.github, self.candidate, NOW)
        self.assertEqual(self.github.writes, [])

    def test_pause_only_before_write(self):
        progress = ArchiveProgress()
        error = GitHubRequestError("http-403", retry_seconds=30)
        with patch("agf.archive.policy.rate_limits.issue_reads_paused", return_value=True):
            with patch.object(self.github, "transport", side_effect=error), self.assertRaises(GitHubRequestError):
                archive_one(self.github, self.candidate, NOW, progress=progress)
            self.assertEqual(progress.failure(error)[0], "deferred")
            self.assertEqual(self.github.writes, [])
            original = self.github._graphql
            def interrupted(query, variables):
                result = original(query, variables)
                if query == ARCHIVE_MUTATION:
                    raise error
                return result
            self.github._graphql = interrupted
            with self.assertRaises(GitHubRequestError):
                archive_one(self.github, self.candidate, NOW, progress=progress)
            self.assertEqual(progress.failure(error)[0], "unconfirmed")
            self.assertEqual(self.github.writes, ["archive"])
            self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
            self.assertEqual(self.github.writes, ["archive"])

    def test_exact_14_days_and_both_close_reasons_and_handed_off(self):
        for reason in ("completed", "not_planned"):
            for labels in ([], ["handed-off"]):
                self.github.item["content"].update({"state_reason": reason, "labels": labels})
                self.assertEqual(archive_candidates(self.github, NOW), [self.candidate])
        self.github.item["content"]["closed_at"] = "2026-11-01T00:00:01Z"
        self.assertEqual(archive_candidates(self.github, NOW), [])

    def test_requires_closed_and_done(self):
        self.github.status = "smoke"
        self.assertEqual(archive_candidates(self.github, NOW), [])
        self.github.status = "done"
        self.github.item["content"]["state"] = "open"
        self.assertEqual(archive_candidates(self.github, NOW), [])

    def test_eligible_card_archives_once_and_readback_confirms(self):
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "archived")
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
        self.assertEqual(self.github.writes, ["archive"])

    def test_reopen_during_archive_restores_same_card(self):
        self.github.reopen_on_archive = True
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "changed")
        self.assertEqual(self.github.writes, ["archive", "unarchive"])
        self.assertIsNone(self.github.item["archived_at"])

    def test_preview_and_write_share_the_same_evidence_gate(self):
        for reason in ("cleanup-missing", "source-not-on-main", "evidence-unavailable"):
            def blocked(candidate, closed_at):
                self.assertEqual((candidate, closed_at), (self.candidate, self.github.issue["closed_at"]))
                return {"kind": "blocked", "reason": reason}

            for dry_run in (True, False):
                self.assertEqual(archive_one(self.github, self.candidate, NOW, evidence=blocked, dry_run=dry_run),
                                 reason)
        self.assertEqual(self.github.writes, [])

        def confirmed(*_):
            return {"kind": "confirmed"}

        self.assertEqual(archive_one(self.github, self.candidate, NOW, evidence=confirmed, dry_run=True), "eligible")
        self.assertEqual(self.github.writes, [])
        self.assertEqual(archive_one(self.github, self.candidate, NOW, evidence=confirmed), "archived")
        self.assertEqual(self.github.writes, ["archive"])

    def test_new_cycle_while_reading_evidence_skips_write(self):
        def reclosed(*_):
            self.github.issue["closed_at"] = "2026-11-15T00:00:00Z"
            return {"kind": "confirmed"}

        self.assertEqual(archive_one(self.github, self.candidate, NOW, evidence=reclosed), "skipped")
        self.assertEqual(self.github.writes, [])

    def test_reclose_during_archive_restarts_the_14_day_period(self):
        self.github.reclose_on_archive = True
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "changed")
        self.assertEqual(self.github.writes, ["archive", "unarchive"])
        self.assertIsNone(self.github.item["archived_at"])

    def test_reopen_between_the_two_reads_aborts_before_write(self):
        original = self.github.transport
        count = 0
        def changed(path, token, *, body=None):
            nonlocal count
            if path == "/repos/Owner/Project/issues/7":
                count += 1
                if count == 2:
                    self.github.issue["state"] = "open"
            return original(path, token, body=body)
        self.github.transport = changed
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
        self.assertEqual(self.github.writes, [])

    def test_lost_archive_response_is_resolved_by_fresh_state(self):
        original = self.github._graphql
        def lost(query, variables):
            result = original(query, variables)
            if query == ARCHIVE_MUTATION:
                raise TimeoutError("synthetic")
            return result
        self.github._graphql = lost
        with self.assertRaises(TimeoutError):
            archive_one(self.github, self.candidate, NOW)
        self.github._graphql = original
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
        self.assertEqual(self.github.writes, ["archive"])

    def test_issue_reopened_before_write_is_not_archived(self):
        self.github.issue["state"] = "open"
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
        self.assertEqual(self.github.writes, [])

    def test_status_changed_before_write_is_not_archived(self):
        self.github.status = "smoke"
        self.assertEqual(archive_one(self.github, self.candidate, NOW), "skipped")
        self.assertEqual(self.github.writes, [])


if __name__ == "__main__":
    unittest.main()
