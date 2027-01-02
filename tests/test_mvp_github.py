import copy
import io
import threading
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock, patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.issues.decision import STATUSES
from agf.controller.store import Store
from agf.issues.worker import process_one
from mvp_errors import GitHubRequestError, read_failure, format_read_failure
from mvp_rate_limits import Credential, RateLimits
from agf.controller.reconciliation import collect_in_background
from agf.github.projects import PROJECT_BATCH_QUERY
from mvp_github import (PROJECT_ID_QUERY, PROJECT_MEMBERSHIP_QUERY, PROJECT_QUERY, STATUS_MUTATION,
                        ARCHIVED_QUERY, UNARCHIVE_MUTATION, GitHub)


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.item = {"id": 41, "node_id": "item1", "content_type": "Issue", "archived_at": None, "project_url": "https://api.github.com/projects/3",
                     "content": {"node_id": "issue1", "number": 7,
                                 "repository_url": "https://api.github.com/repos/Owner/Project"}}
        self.items = [self.item]
        self.link = None
        self.status = "needs-design"
        self.rest_status = None
        self.batch = None
        self.archived = []
        self.membership_has_more = False
        self.membership_issue_visible = True

    def __call__(self, path, token, *, body=None):
        self.calls.append((path, token, body))
        if path == "/repos/Owner/Project":
            return {"id": 20, "full_name": "Owner/Project"}, None
        if path == "/repos/Owner/Project/issues/7":
            return {"number": 7, "node_id": "issue1", "state": "open", "created_at": "2026-11-02T00:00:00Z",
                    "updated_at": "2026-11-02T01:00:00Z"}, None
        if path.startswith("/repos/Owner/Project/issues?") and "state=open" in path:
            return [], None
        if path.startswith("/repos/Owner/Project/issues?"):
            return [{"number": 8, "created_at": "2026-11-02T00:00:00Z"},
                    {"number": 9, "created_at": "2026-10-02T00:00:00Z"},
                    {"number": 11, "created_at": "2026-11-01T00:00:00Z"},
                    {"number": 10, "created_at": "2026-11-02T00:00:00Z", "pull_request": {}}], None
        if "/issues/7/comments?" in path or "/issues/7/events?" in path:
            return [], None
        if path == "/users/Owner/projectsV2/3/fields?per_page=100":
            return [{"id": 23, "node_id": "field1", "name": "Status", "data_type": "single_select"}], None
        if path == "/users/Owner/projectsV2/3/items/41":
            for card in self.items:
                if card.get("id") == 41:
                    return copy.deepcopy(card), None
            raise GitHubRequestError("http-404")
        if path == "/users/Owner/projectsV2/3/items/41?fields=23":
            return self.with_status(self.item), None
        if path.startswith("/users/Owner/projectsV2/3/items?"):
            if "fields=23" in path:
                return [self.with_status(card) for card in self.items], self.link
            return copy.deepcopy(self.items), self.link
        if path == "/users/Owner/projectsV2/3/items/1" and self.archived:
            return copy.deepcopy(self.archived[0]), None
        if path == "/graphql":
            query = body["query"]
            if query == PROJECT_ID_QUERY:
                return {"data": {"user": {"projectV2": {"id": "project1"}}}}, None
            if query == PROJECT_MEMBERSHIP_QUERY:
                items = [
                    {"id": item["node_id"], "isArchived": item["archived_at"] is not None,
                     "project": {"id": "project1"}}
                    for item in self.items
                    if item.get("content", {}).get("node_id") == body["variables"]["issue"]
                ]
                issue = None if not self.membership_issue_visible else {
                    "id": body["variables"]["issue"], "projectItems": {
                        "nodes": items, "totalCount": len(items),
                        "pageInfo": {"hasNextPage": self.membership_has_more},
                    },
                }
                return {"data": {"user": {"projectV2": {"id": "project1"}}, "node": issue}}, None
            if query == ARCHIVED_QUERY:
                nodes = [{"id": item["node_id"], "fullDatabaseId": "1", "isArchived": True}
                         for item in self.archived]
                return {"data": {"user": {"projectV2": {"id": "project1", "items": {
                    "nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}, None
            if query == UNARCHIVE_MUTATION:
                item = self.archived.pop(0)
                item["archived_at"] = None
                self.items.append(item)
                return {"data": {"unarchiveProjectV2Item": {"item": {"id": item["node_id"]}}}}, None
            if query == PROJECT_BATCH_QUERY and self.batch is not None:
                return copy.deepcopy(self.batch), None
            if query == PROJECT_QUERY:
                options = [{"name": name, "id": "option-" + name} for name in sorted(STATUSES)]
                field = {"id": "field1", "name": "Status", "dataType": "SINGLE_SELECT", "options": options}
                value = None if self.status is None else {"name": self.status, "optionId": "option-" + self.status,
                                                         "field": {"id": "field1"}}
                return {"data": {"user": {"projectV2": {"id": "project1"}},
                                 "node": {"id": "item1", "isArchived": bool(self.archived),
                                          "project": {"id": "project1", "statusField": field}, "status": value}}}, None
            if query == STATUS_MUTATION:
                return {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "item1"}}}}, None
        raise AssertionError("unexpected fake request: " + path)


    def with_status(self, card):
        card = copy.deepcopy(card)
        value = (None if self.rest_status is None else
                 {"id": "option-" + self.rest_status, "name": {"raw": self.rest_status}})
        card["fields"] = [{"id": 23, "name": "Status", "data_type": "single_select", "value": value}]
        return card


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.github = GitHub(repository_id=20, owner="Owner", repository="Project", project_owner="Owner",
                             project_number=3, app_token=lambda: "synthetic-app-token",
                             project_token="synthetic-project-token", transport=self.transport)

    def test_broker_card_reports_routes_without_card_data(self):
        from request_counts import project_card_read, report

        with redirect_stderr(io.StringIO()):
            report()
        item = self.transport.item
        hint = ("issue1", 41, "item1", item["project_url"])
        for route in ("full", "reuse", "shortcut", "fallback", "error"):
            with self.subTest(route=route):
                if route in ("shortcut", "fallback", "error"):
                    self.github.scan_locators[7] = hint
                if route == "reuse":
                    self.github._card_locator = hint
                self.transport.membership_has_more = route == "fallback"
                if route == "error":
                    self.transport.items.append(item | {"id": 42, "node_id": "item2"})
                    with self.assertRaisesRegex(ValueError, "Ambiguous Project card"):
                        with project_card_read(20) as record:
                            self.github._find_card(7, "issue1", verify_hint=True, record_path=record)
                else:
                    with project_card_read(20) as record:
                        self.assertEqual(self.github._find_card(7, "issue1", verify_hint=True, record_path=record), item)
        with redirect_stderr(io.StringIO()) as output:
            report()
            for route in ("full", "reuse", "shortcut", "fallback", "error"):
                self.assertRegex(output.getvalue(), rf"FLOW project-card-reads: repo=20 route={route} reads=1 cpu_ns=[0-9]+")
            self.assertNotIn("issue1", output.getvalue())
        with redirect_stderr(io.StringIO()) as output:
            report()
        self.assertNotIn("project-card-reads", output.getvalue())

    def test_gate_locator_uses_small_current_membership_response(self):
        item = self.transport.item
        self.github.scan_locators[7] = ("issue1", 41, "item1", item["project_url"])

        self.assertEqual(self.github._find_card(7, "issue1", verify_hint=True), item)
        self.assertEqual([path for path, _, _ in self.transport.calls],
                         ["/users/Owner/projectsV2/3/items/41", "/graphql"])

    def test_previous_fresh_read_does_not_require_a_membership_query(self):
        item = self.transport.item
        self.github._card_locator = ("issue1", 41, "item1", item["project_url"])

        self.assertEqual(self.github._find_card(7, "issue1", verify_hint=True), item)
        self.assertEqual([path for path, _, _ in self.transport.calls],
                         ["/users/Owner/projectsV2/3/items/41"])

    def test_gate_locator_does_not_hide_card_added_after_scan(self):
        item = self.transport.item
        self.github.scan_locators[7] = ("issue1", 41, "item1", item["project_url"])
        self.transport.items.append(item | {"id": 42, "node_id": "item2"})

        with self.assertRaisesRegex(ValueError, "Ambiguous Project card"):
            self.github._find_card(7, "issue1", verify_hint=True)
        self.assertEqual([path for path, _, _ in self.transport.calls],
                         ["/users/Owner/projectsV2/3/items/41", "/graphql",
                          "/users/Owner/projectsV2/3/items?per_page=100"])

    def test_gate_locator_falls_back_when_membership_is_incomplete(self):
        for field in ("membership_has_more", "membership_issue_visible"):
            with self.subTest(field=field), patch.object(self.transport, field, field == "membership_has_more"):
                item = self.transport.item
                self.transport.calls.clear()
                self.github.scan_locators[7] = ("issue1", 41, "item1", item["project_url"])
                self.assertEqual(self.github._find_card(7, "issue1", verify_hint=True), item)
                self.assertEqual([path for path, _, _ in self.transport.calls],
                                 ["/users/Owner/projectsV2/3/items/41", "/graphql",
                                  "/users/Owner/projectsV2/3/items?per_page=100"])

    def test_snapshot_and_real_status_attempt_reach_background_metrics(self):
        import request_counts
        with redirect_stderr(io.StringIO()):
            request_counts.report()
        with request_counts.worker_step("background", 20) as step:
            self.github.read(20, 7)
            self.github.set_status(20, 7, "review")
            self.github.read(20, 7)
            step.finish({"kind": "completed"})
        with redirect_stderr(io.StringIO()) as log:
            request_counts.report()
        self.assertIn("FLOW background-steps: repo=20 outcome=completed write=attempted "
                      "steps=1 attempts=0 deferred=0 snapshots=2", log.getvalue())

    def test_worker_checkpoint_and_write_transport_budgets(self):
        for status, expected_calls, expected_mutations in (
            ("agent-ready", 13, 0),
            ("needs-design", 20, 1),
        ):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                backend = FakeTransport()
                backend.status = status

                def transport(path, token, *, body=None):
                    response = backend(path, token, body=body)
                    if "/comments?" in path:
                        return [{"id": 77, "user": {"id": 10},
                                 "body": "[FLOW]\nRola: Designer\nStan docelowy: agent-ready\n"
                                         "Wykonano: Projekt.\nNastępny krok: Kod.",
                                 "created_at": "2026-11-02T00:01:00Z",
                                 "updated_at": "2026-11-02T00:01:00Z"}], None
                    if (body or {}).get("query") == STATUS_MUTATION:
                        backend.status = "agent-ready"
                    return response

                github = GitHub(repository_id=20, owner="Owner", repository="Project",
                                project_owner="Owner", project_number=3, app_token=lambda: "app",
                                project_token="project", transport=transport)
                store = Store(Path(directory) / "state.sqlite")
                store.initialize()
                store.enqueue(20, 7)
                result = process_one(store, github, enrolled_at="2026-11-01T00:00:00Z",
                                     trusted_authors=frozenset({10}))
                self.assertEqual(result["kind"], "completed")
                self.assertEqual(backend.status, "agent-ready")
                self.assertEqual(store.get(20, 7)["comment_id"], 77)
                self.assertEqual(len(backend.calls), expected_calls)
                self.assertEqual(sum((body or {}).get("query") == STATUS_MUTATION
                                     for _, _, body in backend.calls), expected_mutations)

    def test_checkpoint_history_uses_one_page_and_preserves_canonical_fallback(self):
        import request_counts
        paths_by_case = {
            "match": ("timeline-match", 5, 0),
            "paginated": ("timeline-fallback", 7, 0),
            "missing-reopen": ("timeline-fallback", 7, 0),
            "edited": ("timeline-fallback", 7, 0),
            "404": ("timeline-fallback", 7, 0),
            "skip": ("full-direct", 6, 0),
            "direct": ("full-direct", 6, 0),
            "deferred": ("incomplete", 1, 1),
        }
        for case, (expected_path, attempts, deferred) in paths_by_case.items():
            with self.subTest(case=case):
                paths = []
                reads = FakeTransport()
                comment = {"id": 77, "user": {"id": 10}, "body": "Original",
                           "created_at": "2026-11-02T00:01:00Z", "updated_at": "2026-11-02T00:01:00Z"}
                reopen = {"event": "reopened", "id": 78, "created_at": "2026-11-03T00:01:00Z"}

                def transport(path, token, *, body=None):
                    paths.append(path)
                    if "/timeline?" in path:
                        if case == "deferred":
                            raise GitHubRequestError("rate-deferred")
                        if case == "404":
                            raise GitHubRequestError("http-404")
                        timeline = [{"event": "commented", **comment}]
                        if case != "missing-reopen":
                            timeline.append(reopen)
                        return timeline, "next page" if case == "paginated" else None
                    if "/comments?" in path:
                        return [comment], None
                    if "/events?" in path:
                        return [reopen], None
                    data, link = reads(path, token, body=body)
                    if path.endswith("/issues/7"):
                        data["comments"] = 2 if case == "skip" else 1
                    return data, link

                def measured_transport(path, token, *, body=None):
                    with request_counts.measure(token, "core"):
                        return transport(path, token, body=body)

                github = GitHub(repository_id=20, owner="Owner", repository="Project", project_owner="Owner",
                                project_number=3, app_token=lambda: "app", project_token="project",
                                transport=measured_transport)
                with redirect_stderr(io.StringIO()):
                    request_counts.report()
                with github.invocation_scope():
                    current = github.read(20, 7)
                    paths.clear()
                    if case == "edited":
                        comment["body"] = "Edited"
                    with request_counts.worker_step("background", 20) as step:
                        try:
                            with request_counts.background_reread("verify-checkpoint"):
                                fresh = (github.read(20, 7) if case == "direct"
                                         else github.read_checkpoint(20, 7, current))
                        except GitHubRequestError:
                            if case != "deferred":
                                raise
                            fresh = None
                        step.finish({"kind": "completed" if fresh else "read-failed"})
                    with redirect_stderr(io.StringIO()) as log:
                        request_counts.report()
                    outcome = "read-failed" if case == "deferred" else "completed"
                    budget = f"outcome={outcome} reads=1 attempts={attempts} deferred={deferred}"
                    self.assertIn(f"FLOW checkpoint-reads: repo=20 path={expected_path} {budget}", log.getvalue())
                    self.assertIn(f"FLOW background-rereads: repo=20 reason=verify-checkpoint {budget}",
                                  log.getvalue())
                    self.assertEqual(len(paths), attempts + deferred)
                    if case == "deferred":
                        self.assertIsNone(fresh)
                        continue
                    self.assertIsNotNone(fresh)
                    self.assertEqual(fresh["latest_reopen"], current["latest_reopen"])
                    if case == "match":
                        self.assertEqual(fresh, current)
                        self.assertEqual(len(paths), 5)
                        self.assertFalse(any("/comments?" in path or "/events?" in path for path in paths))
                    else:
                        self.assertEqual(fresh["comments"][0]["body"], comment["body"])
                        self.assertEqual(any("/timeline?" in path for path in paths), case not in ("skip", "direct"))
                        self.assertTrue(any("/comments?" in path for path in paths))
                        self.assertTrue(any("/events?" in path for path in paths))

    def test_read_binds_repo_issue_card_and_separate_identities(self):
        snapshot = self.github.read(20, 7)
        self.assertEqual((snapshot["state"], snapshot["status"], snapshot["item_id"]), ("OPEN", "needs-design", "item1"))
        for path, token, _ in self.transport.calls:
            self.assertEqual(token, "synthetic-app-token" if path.startswith("/repos/") else "synthetic-project-token")

    def test_status_mapping_is_bounded_and_never_caches_the_value(self):
        from unittest.mock import patch
        self.transport.status = None
        with patch("mvp_github.time.monotonic", return_value=0) as clock:
            for status in ("done", "review"):
                self.transport.rest_status = status
                self.assertEqual(self.github.read(20, 7)["status"], status)
            def listings():
                return sum("/fields?" in path for path, _, _ in self.transport.calls)
            self.assertEqual(listings(), 1)
            clock.return_value = 300
            self.assertEqual(self.github._project_status_field_id("field1"), 23)
            self.assertEqual(listings(), 2)
            with self.assertRaises(ValueError):
                self.github._project_status_field_id("replacement")
            self.assertEqual(listings(), 3)
            self.assertEqual(self.github._project_status_field_id("field1"), 23)
            self.assertEqual(listings(), 4)
            self.github.project_number = 4
            with self.assertRaisesRegex(AssertionError, "projectsV2/4/fields"):
                self.github._project_status_field_id("field1")

    def test_read_rest_pages_preserves_filters_and_rejects_an_incomplete_second_page(self):
        path = "/repos/Owner/Project/issues"
        token = "synthetic-app-token"
        link = '<https://api.github.com/repositories/20/issues?page=2>; rel="next"'
        transport = Mock(side_effect=[([{"number": 7}], link), ({"incomplete": True}, None)])
        self.github.transport = transport
        with self.assertRaisesRegex(ValueError, "Invalid GitHub page"):
            self.github.read_rest_pages(path, token, params={"state": "open"})
        self.assertEqual([call.args for call in transport.call_args_list], [
            (path + "?state=open&per_page=100&page=1", token),
            (path + "?state=open&per_page=100&page=2", token),
        ])

    def test_known_card_skips_project_pagination_but_reads_new_status(self):
        self.github.read(20, 7)
        self.transport.calls.clear()
        self.transport.status = "review"
        self.assertEqual(self.github.read(20, 7)["status"], "review")
        paths = [path for path, _, _ in self.transport.calls]
        self.assertIn("/users/Owner/projectsV2/3/items/41", paths)
        self.assertFalse(any("/items?" in path for path in paths))
        self.assertEqual(paths.count("/repos/Owner/Project/issues/7"), 2)

    def test_closed_background_keeps_history_and_rechecks_issue(self):
        content = self.transport.item["content"]
        content.update(state="closed", created_at="2026-11-02T00:00:00Z",
                       updated_at="2026-11-03T00:00:00Z", closed_at="2026-11-03T00:00:00Z")
        self.transport.status = "done"
        def transport(path, token, *, body=None):
            data, link = self.transport(path, token, body=body)
            if path.endswith("/issues/7"):
                data = dict(content)
            return data, link
        self.github.transport = transport
        self.github.closed_scan_nodes = {"issue1"}
        expected = self.github.read(20, 7)
        self.assertEqual(len(self.transport.calls), 7)
        self.github.scan_locators = {7: ("issue1", 41, "item1", self.transport.item["project_url"])}
        self.transport.calls.clear()
        self.assertEqual(self.github.read_background(20, 7), expected)
        self.assertEqual(len(self.transport.calls), 6)
        for endpoint in ("/comments?", "/events?"):
            self.assertTrue(any(endpoint in call[0] for call in self.transport.calls))
        self.github.transport = self.transport  # App now sees an open issue.
        self.github.scan_locators = {7: ("issue1", 41, "item1", self.transport.item["project_url"])}
        self.transport.calls.clear()
        with self.github.invocation_scope(), patch("mvp_github.background_reread") as metric:
            self.assertEqual(self.github.read_background(20, 7)["state"], "OPEN")
        metric.assert_called_once_with("stale-scan-hint")
        self.assertEqual(len(self.transport.calls), 12)

    def test_scan_locator_reads_live_card_without_relisting_three_pages(self):
        def transport(path, token, *, body=None):
            if "/items?" in path:
                page = int(path.split("after=")[1]) if "after=" in path else 1
                self.transport.calls.append((path, token, body))
                if page < 3:
                    return [], f'<https://api.github.com/users/Owner/projectsV2/3/items?after={page+1}>; rel="next"'
                return [self.transport.item], None
            return self.transport(path, token, body=body)

        self.github.transport = transport
        self.github.reconciliation_candidates("2026-11-01T00:00:00Z")
        hints = self.github.scan_locators.copy()
        self.assertIn(7, hints)
        costs = []
        for locators in ({}, hints):
            self.github._card_locator = None
            self.github.scan_locators = locators
            self.transport.calls.clear()
            self.transport.status = "review"
            self.assertEqual(self.github.read(20, 7)["status"], "review")
            costs.append(len(self.transport.calls))
        self.assertEqual(costs, [9, 7])
        self.assertFalse(self.github.scan_locators)
        self.transport.status = "smoke"
        self.assertEqual(self.github.read(20, 7)["status"], "smoke")

    def test_scan_hint_for_missing_item_falls_back_to_inventory(self):
        self.github.scan_locators = {7: ("issue1", 41, "item1", self.transport.item["project_url"])}
        self.transport.item["id"] = 42
        self.github.read(20, 7)
        self.assertTrue(any("/items?" in call[0] for call in self.transport.calls))

    def test_stale_locator_restarts_discovery_and_rejects_ambiguity(self):
        self.github.read(20, 7)
        original = self.transport.item
        self.transport.items = [dict(original, id=42), dict(original, id=43)]
        with self.assertRaisesRegex(ValueError, "Ambiguous Project"):
            self.github.read(20, 7)
        self.assertIsNone(self.github._last)

    def test_archived_target_falls_back_to_archive_discovery(self):
        self.github.read(20, 7)
        base = self.transport
        base.archived = [dict(base.item, archived_at="2026-11-01T00:00:00Z")]
        base.items = []
        targeted = []

        def transport(path, token, *, body=None):
            if path == "/users/Owner/projectsV2/3/items/41":
                targeted.append(path)
                return copy.deepcopy(base.archived[0]), None
            return base(path, token, body=body)

        self.github.transport = transport
        self.assertTrue(self.github.read(20, 7)["archived_card"])
        self.assertEqual(len(targeted), 1)
        self.assertIsNone(self.github._card_locator)
        with self.assertRaises(ValueError):
            self.github.set_status(20, 7, "review")

    def test_targeted_permission_and_rate_errors_do_not_start_pagination(self):
        for category in ("http-403", "http-429", "rate-deferred"):
            with self.subTest(category=category):
                self.setUp()
                self.github.read(20, 7)
                base = self.transport
                base.calls.clear()

                def transport(path, token, *, body=None):
                    if path == "/users/Owner/projectsV2/3/items/41":
                        raise GitHubRequestError(category, retry_seconds=30)
                    return base(path, token, body=body)

                self.github.transport = transport
                with self.assertRaises(GitHubRequestError) as err:
                    self.github.read(20, 7)
                self.assertEqual((err.exception.category, err.exception.retry_seconds), (category, 30))
                self.assertFalse(any("/items?" in path for path, _, _ in base.calls))
                self.assertIsNone(self.github._last)

    def test_write_uses_only_latest_verified_item_and_options(self):
        with self.assertRaises(ValueError):
            self.github.set_status(20, 7, "agent-ready")
        self.github.read(20, 7)
        self.github.set_status(20, 7, "agent-ready")
        mutations = [body for path, _, body in self.transport.calls if path == "/graphql" and body["query"] == STATUS_MUTATION]
        self.assertEqual(mutations[0]["variables"]["item"], "item1")
        self.assertEqual(mutations[0]["variables"]["value"], {"singleSelectOptionId": "option-agent-ready"})
        with self.assertRaises(ValueError):
            self.github.set_status(20, 7, "review")

    def test_issue_change_during_read_has_safe_distinct_diagnostic(self):
        original = self.transport
        count = 0

        def changed(path, token, *, body=None):
            nonlocal count
            value, link = original(path, token, body=body)
            if path == "/repos/Owner/Project/issues/7":
                count += 1
                if count == 2:
                    value["updated_at"] = "2026-11-02T01:00:01Z"
            return value, link

        self.github.transport = changed
        with self.assertRaises(ValueError) as observed:
            self.github.read(20, 7)
        line = format_read_failure(read_failure("snapshot", observed.exception))
        self.assertEqual(line, "FLOW retry: issue-changed stage=snapshot")
        self.assertIsNone(self.github._last)
        with self.assertRaises(ValueError):
            self.github.set_status(20, 7, "agent-ready")

    def test_failed_reread_discards_prior_valid_write_context(self):
        self.github.read(20, 7)
        original = self.transport
        issue_path = "/repos/Owner/Project/issues/7"
        headers = 0
        drift = True

        def changed(path, token, *, body=None):
            nonlocal headers
            value, link = original(path, token, body=body)
            if drift and path == issue_path:
                headers += 1
                if headers == 2:
                    value = dict(value, updated_at="2026-11-02T01:00:01Z")
            return value, link

        def mutations():
            return [body for path, _, body in original.calls
                    if path == "/graphql" and body["query"] == STATUS_MUTATION]

        self.github.transport = changed
        with self.assertRaisesRegex(ValueError, "^Issue changed during read$"):
            self.github.read(20, 7)
        self.assertEqual(headers, 2)
        before = len(original.calls)
        with self.assertRaisesRegex(ValueError, "^Unverified write target$"):
            self.github.set_status(20, 7, "review")
        self.assertEqual(mutations(), [])
        self.assertEqual(len(original.calls), before)

        drift = False
        self.github.read(20, 7)
        self.github.set_status(20, 7, "review")
        sent = mutations()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["variables"]["item"], "item1")
        self.assertEqual(sent[0]["variables"]["value"], {"singleSelectOptionId": "option-review"})

    def test_missing_card_is_distinguished_without_adding_it(self):
        self.transport.items = []
        self.assertTrue(self.github.read(20, 7)["missing_card"])

    def test_archived_private_item_is_matched_by_rest_and_restored_without_duplicate(self):
        self.transport.items = []
        self.transport.archived = [{**copy.deepcopy(self.transport.item), "archived_at": "2026-11-01T00:00:00Z"}]
        snapshot = self.github.read(20, 7)
        self.assertTrue(snapshot["archived_card"])
        with self.assertRaises(ValueError):
            self.github.set_status(20, 7, "needs-design")
        self.github.unarchive(20, 7)
        after = self.github.read(20, 7)
        self.assertFalse(after["archived_card"])
        self.assertEqual(after["item_id"], snapshot["item_id"])
        with self.assertRaises(ValueError):
            self.github.unarchive(20, 7)

    def test_archived_lookup_rejects_repeated_cursor_or_changed_project_on_page_two(self):
        archived = {**copy.deepcopy(self.transport.item), "archived_at": "2026-11-01T00:00:00Z"}
        node = {"id": archived["node_id"], "fullDatabaseId": "1", "isArchived": True}

        def page(project_id, nodes, has_next, cursor):
            return {"data": {"user": {"projectV2": {"id": project_id, "items": {
                "nodes": nodes, "pageInfo": {"hasNextPage": has_next, "endCursor": cursor}}}}}}, None

        cases = {
            "repeated cursor": (page("project1", [], True, "c1"), ValueError, "Invalid archived Project cursor"),
            "changed project": (page("project2", [node], False, None), ValueError, "Unknown Project"),
            "positive control": (page("project1", [node], False, None), None, None),
        }
        for case, (second, error, message) in cases.items():
            with self.subTest(case=case):
                backend = FakeTransport()
                backend.items = []
                backend.archived = [copy.deepcopy(archived)]
                afters = []

                def transport(path, token, *, body=None, backend=backend, afters=afters, second=second):
                    if path == "/graphql" and body is not None and body["query"] == ARCHIVED_QUERY:
                        afters.append(body["variables"]["after"])
                        return page("project1", [], True, "c1") if len(afters) == 1 else copy.deepcopy(second)
                    return backend(path, token, body=body)

                github = GitHub(repository_id=20, owner="Owner", repository="Project", project_owner="Owner",
                                project_number=3, app_token=lambda: "synthetic-app-token",
                                project_token="synthetic-project-token", transport=transport)
                if error is None:
                    self.assertTrue(github.read(20, 7)["archived_card"])
                else:
                    with self.assertRaisesRegex(error, message):
                        github.read(20, 7)
                    with self.assertRaisesRegex(ValueError, "Unverified archived Project item"):
                        github.unarchive(20, 7)
                self.assertEqual(afters, [None, "c1"])
                queries = [body["query"] for path, _, body in backend.calls if path == "/graphql"]
                self.assertNotIn(UNARCHIVE_MUTATION, queries)
                self.assertNotIn(STATUS_MUTATION, queries)
                self.assertFalse([c for c in backend.calls if c[0] != "/graphql" and c[2] is not None])

    def test_archived_search_collision_cannot_restore_other_issue(self):
        self.transport.items = []
        other = copy.deepcopy(self.transport.item)
        other["archived_at"] = "2026-11-01T00:00:00Z"
        other["content"]["node_id"] = "unrelated"
        self.transport.archived = [other]
        self.assertTrue(self.github.read(20, 7)["missing_card"])

    def test_reconciliation_finds_archived_issue_reopened_since_enrollment(self):
        original = self.transport
        def reopened(path, token, *, body=None):
            if path.startswith("/repos/Owner/Project/issues?"):
                return [{"number": 7, "node_id": "issue1", "state": "open",
                         "created_at": "2026-10-01T00:00:00Z"}], None
            return original(path, token, body=body)
        self.transport.items = []
        self.transport.archived = [{**copy.deepcopy(self.transport.item), "archived_at": "2026-11-01T00:00:00Z"}]
        self.github.transport = reopened
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()), [7])

    def test_missing_issue_identity_or_duplicate_never_means_absent(self):
        self.transport.items = [{**self.transport.item, "content": None}]
        with self.assertRaises(ValueError):
            self.github.read(20, 7)
        self.transport.items = [self.transport.item, {**self.transport.item, "node_id": "item2"}]
        with self.assertRaises(ValueError):
            self.github.read(20, 7)

    def test_bad_next_link_fails_closed_and_empty_status_is_supported(self):
        self.transport.link = "bad pagination"
        with self.assertRaises(ValueError):
            self.github.read(20, 7)
        self.transport.link = None
        self.transport.status = None
        self.assertIsNone(self.github.read(20, 7)["status"])


    def test_graphql_null_uses_same_project_token_for_explicit_rest_field(self):
        self.transport.status = None
        self.transport.rest_status = "done"
        self.assertEqual(self.github.read(20, 7)["status"], "done")
        self.assertEqual(self.github.active_project_status("issue1"), "done")
        reads = [(path, token) for path, token, body in self.transport.calls
                 if "/fields?" in path or "/items/41?" in path]
        self.assertEqual(reads, [
            ("/users/Owner/projectsV2/3/fields?per_page=100", "synthetic-project-token"),
            ("/users/Owner/projectsV2/3/items/41?fields=23", "synthetic-project-token"),
            ("/users/Owner/projectsV2/3/items/41?fields=23", "synthetic-project-token"),
        ])

    def test_unverified_rest_identity_or_option_leaves_status_unavailable(self):
        self.transport.status = None
        self.transport.rest_status = "done"
        original = self.transport
        for change in (
                lambda card: card.update(id=43),
                lambda card: card.update(node_id="another-item"),
                lambda card: card.update(project_url="https://api.github.com/projects/99"),
                lambda card: card.update(archived_at="2026-11-02T00:00:00Z"),
                lambda card: card["content"].update(node_id="another-issue"),
                lambda card: card["fields"][0].update(id=24),
                lambda card: card["fields"][0]["value"].update(id="unknown-option"),
                lambda card: card["fields"][0]["value"].update(name={"raw": "smoke"})):
            with self.subTest(change=change):
                def modified(path, token, *, body=None):
                    result, link = original(path, token, body=body)
                    if path == "/users/Owner/projectsV2/3/items/41?fields=23":
                        change(result)
                    return result, link
                self.github.transport = modified
                with self.assertRaises(ValueError):
                    self.github.read(20, 7)
                with self.assertRaises(ValueError):
                    self.github.set_status(20, 7, "done")

    def test_active_status_requires_exactly_one_live_card(self):
        with self.assertRaisesRegex(ValueError, "Invalid issue identity"):
            self.github.active_project_status("")
        self.assertEqual(self.transport.calls, [])
        card = self.transport.item
        for items in ([], [card, card], [dict(card, archived_at="2026-11-02T00:00:00Z")]):
            with self.subTest(items=items):
                self.transport.items = items
                with self.assertRaisesRegex(ValueError, "Project card unavailable"):
                    self.github.active_project_status("issue1")

    def test_hidden_status_rejects_ambiguous_rest_schema_then_fetches_again(self):
        self.transport.status = None
        self.transport.rest_status = "done"
        original = self.transport
        for case in ("pagination", "duplicate", "wrong project field"):
            with self.subTest(case=case):
                def incomplete(path, token, *, body=None):
                    data, link = original(path, token, body=body)
                    if path.endswith("/fields?per_page=100"):
                        if case == "pagination":
                            return data, "another page"
                        if case == "duplicate":
                            data.append(data[0].copy())
                        else:
                            data[0]["node_id"] = "other"
                    return data, link

                self.github.transport = incomplete
                with self.assertRaisesRegex(ValueError, "REST Project field"):
                    self.github.read(20, 7)
        self.assertFalse(any("fields=23" in path for path, _, _ in original.calls))
        self.github.transport = original
        self.assertEqual(self.github.read(20, 7)["status"], "done")
        self.assertEqual(sum("/fields?" in path for path, _, _ in original.calls), 4)

    def test_batch_rejects_changed_or_duplicate_rest_cards_for_hidden_done(self):
        self._historical_done()["status"] = None
        original = self.transport
        original.rest_status = "done"
        for case in ("missing id", "archived", "duplicate", "unrelated"):
            with self.subTest(case=case):
                observed = []

                def changed(path, token, *, body=None):
                    data, link = original(path, token, body=body)
                    if "/items?" in path and "fields=23" in path:
                        observed.append(path)
                        if case == "missing id":
                            data[0].pop("node_id")
                        elif case == "archived":
                            data[0]["archived_at"] = "2026-11-03T00:00:00Z"
                        elif case == "duplicate":
                            data.append(data[0].copy())
                        else:
                            data[0]["node_id"] = "different"
                    return data, link

                self.github.transport = changed
                candidates = self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set())
                self.assertEqual(len(observed), 1)
                self.assertEqual(candidates, [7, 8, 11])

    def test_batch_falls_back_to_rest_for_hidden_done(self):
        node = self._historical_done()
        node["status"] = None
        self.transport.rest_status = "done"
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()), [8, 11])
        self.transport.rest_status = None
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))



    def test_selective_executor_uses_verified_rest_status(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        import json
        from agf.promotion.executor import run_prepared_promotion

        self.transport.status = None
        project = {"repository_id": 20, "owner": "Owner", "repository": "Project",
                   "project_owner": "Owner", "project_number": 3, "selective_request_path": "fixture"}
        staged = {"manifest": {"repository_id": 20, "main": "a"*40, "smoke": "b"*40,
                               "candidate": "c"*40, "tree": "d"*40, "sources":
                               [{"pr": 2, "issue": 7, "cycle": 6, "sha": "e"*40, "method": "merge"}]},
                  "pr": 3, "policy": {"app_id": 52}, "run_id": 11, "job_id": 12}

        def inspect_candidate(read, project_status, repository, manifest, pr, app_id, **kwargs):
            self.assertEqual(project_status(7), expected)
            return {"kind": "blocked", "reason": "fixture-missing-ci"}

        def inspect_executor(_journal, _manifest, pr, *, observe, **_kwargs):
            self.assertEqual(observe(20, pr)["kind"], "blocked")
            return "waiting-or-stale"

        with TemporaryDirectory() as tmp, patch(
            "agf.promotion.executor.read_private_file", return_value=json.dumps(staged).encode()
        ), patch("agf.promotion.executor.verify_and_squash", side_effect=inspect_executor), patch(
            "agf.promotion.executor.observe_candidate", side_effect=inspect_candidate
        ):
            for expected in ("done", None):
                self.transport.rest_status = expected
                result = run_prepared_promotion(self.transport, "synthetic-app-token", project,
                                                project_token="synthetic-project-token",
                                                journal_path=Path(tmp) / "selective.sqlite")
                self.assertEqual(result, "waiting-checks")
        self.assertFalse(any(body and str(body.get("query", "")).lstrip().startswith("mutation")
                             for _, _, body in self.transport.calls))


    def test_unknown_repository_and_unsafe_path_are_rejected(self):
        with self.assertRaises(ValueError):
            self.github.read(21, 7)
        with self.assertRaises(ValueError):
            GitHub(repository_id=20, owner="Owner", repository="..", project_owner="Owner", project_number=3,
                   app_token=lambda: "synthetic", project_token="synthetic", transport=self.transport)

    def test_comments_follow_next_link_even_on_short_page(self):
        original = self.transport
        def paginated(path, token, *, body=None):
            if "/issues/7/comments?" in path:
                if path.endswith("&page=1"):
                    return [{"id": 1, "user": {"id": 10}, "body": "a", "created_at": "2026-11-02T00:00:00Z", "updated_at": "2026-11-02T00:00:00Z"}], \
                        '<https://api.github.com/repos/Owner/Project/issues/7/comments?per_page=100&page=2>; rel="next"'
                return [{"id": 2, "user": {"id": 10}, "body": "b", "created_at": "2026-11-02T01:00:00Z", "updated_at": "2026-11-02T01:00:00Z"}], None
            return original(path, token, body=body)
        self.github.transport = paginated
        self.assertEqual([c["id"] for c in self.github.read(20, 7)["comments"]], [1, 2])

    def test_incomplete_second_snapshot_defers_write_until_restart_reads_all_pages(self):

        self.transport.status = "review"
        second_pages = 0
        writes = []
        clock = 1000

        def transport(path, token, *, body=None):
            nonlocal second_pages
            if "/issues/7/comments?" in path:
                if path.endswith("&page=1"):
                    return [], '<https://api.github.com/repos/Owner/Project/issues/7/comments?page=2>; rel="next"'
                self.assertTrue(path.endswith("&page=2"))
                second_pages += 1
                return ({"incomplete": True} if second_pages == 2 else []), None
            if body and body.get("query") == STATUS_MUTATION:
                writes.append(body)
                self.transport.status = "needs-design"
            return self.transport(path, token, body=body)

        self.github.transport = transport
        options = dict(enrolled_at="2026-11-01T00:00:00Z", trusted_authors=frozenset({1}))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "flow.sqlite"
            store = Store(path, clock=lambda: clock)
            store.initialize()
            store.enqueue(20, 7)
            failure = process_one(store, self.github, **options)
            self.assertEqual(failure["kind"], "read-failed")
            self.assertEqual(failure["stage"], "verify-snapshot")
            self.assertEqual(writes, [])
            self.assertIsNone(store.get(20, 7)["uncertain_since"])
            restarted = Store(path, clock=lambda: clock)
            self.assertEqual(process_one(restarted, self.github, **options)["kind"], "idle")
            clock += 61
            self.assertEqual(process_one(restarted, self.github, **options)["kind"], "completed")
            self.assertEqual(process_one(restarted, self.github, **options)["kind"], "idle")
            self.assertEqual(len(writes), 1)
            self.assertEqual(second_pages, 5)

    def test_reconciliation_includes_existing_cards_and_new_issues_only(self):
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z"), [7, 8, 11])

    def _historical_done(self):
        item = self.transport.item
        item["content"].update({"state": "closed", "created_at": "2026-10-01T00:00:00Z",
                                "updated_at": "2026-10-02T00:00:00Z", "closed_at": "2026-10-02T00:00:00Z"})
        field = {"id": "field1", "name": "Status", "dataType": "SINGLE_SELECT",
                 "options": [{"name": name, "id": "option-" + name} for name in sorted(STATUSES)]}
        node = {"id": "item1", "isArchived": False,
                "status": {"name": "done", "optionId": "option-done", "field": {"id": "field1"}}}
        self.transport.batch = {"data": {"user": {"projectV2": {"id": "project1", "statusField": field,
            "items": {"nodes": [node], "pageInfo": {"hasNextPage": False, "endCursor": "cursor1"}}}}}}
        return node

    def test_full_worker_pass_then_restart_reduces_calls_without_skipping_nightly(self):
        self._historical_done()
        self.transport.status = "done"
        content = self.transport.item["content"]
        content["comments"] = 0
        def transport(path, token, *, body=None):
            data, link = self.transport(path, token, body=body)
            if path.endswith("/issues/7"):
                data = dict(content)
            if "/issues?" in path and "state=open" not in path:
                data = [dict(content)]
            return data, link
        self.github.transport = transport
        boundary = "2026-09-01T00:00:00Z"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "flow.sqlite"
            store = Store(path)
            store.initialize()
            store.enable_scheduling()
            store.enqueue(20, 7)
            store.complete(20, 7, 1)
            self.transport.calls.clear()
            self.assertEqual(self.github.reconciliation_candidates(boundary, {7}), [7])
            store.enqueue(20, 7, scan=True)
            from agf.controller.reconciliation import Rotation
            row = store.next_pending(Rotation().selection())
            self.assertEqual(row["foreground"], 0)
            result = process_one(store, self.github, enrolled_at=boundary, trusted_authors=frozenset({1}), row=row)
            self.assertEqual(result["kind"], "completed")
            self.assertEqual(len(self.transport.calls), 10)
            fresh = Store(path)
            fresh.enable_scheduling()
            self.transport.calls.clear()
            proofs = fresh.startup_proofs(20)
            self.assertEqual(self.github.reconciliation_candidates(boundary, {7}, proofs=proofs), [])
            self.assertEqual(len(self.transport.calls), 5)
            self.assertEqual(self.github.reconciliation_candidates(boundary, {7}), [7])

    def test_restart_needs_matching_issue_cycle_card_and_fresh_done(self):
        from mvp_github import closed_version
        node = self._historical_done()
        content = self.transport.item["content"]
        content["comments"] = 0
        live = dict(content)
        opened = []
        def transport(path, token, *, body=None):
            if "/issues?" in path:
                return (opened if "state=open" in path else [live]), None
            return self.transport(path, token, body=body)
        self.github.transport = transport
        proofs = {7: closed_version(content, "item1")}
        def scan(**options):
            return self.github.reconciliation_candidates("2026-09-01T00:00:00Z", {7}, **options)
        self.assertEqual(scan(), [7])  # nightly
        self.assertEqual(scan(proofs=proofs), [])
        for field, value in (("comments", 1), ("closed_at", None), ("state", "open"),
                             ("node_id", "other"), ("updated_at", "2026-11-02T00:00:00Z")):
            live[field] = value
            self.assertEqual(scan(proofs=proofs), [7], field)
            live.update(content)
        opened.append(dict(live, state="open"))
        self.assertEqual(scan(proofs=proofs), [7])
        opened.clear()
        node["status"].update(name="review", optionId="option-review")
        self.assertEqual(scan(proofs=proofs), [7])
        self.transport.batch = None
        self.assertEqual(scan(proofs=proofs), [7])

    def test_background_scan_discards_project_pages_on_repeated_cursor(self):
        cursor = '<https://api.github.com/users/Owner/projectsV2/3/items?per_page=100&after=cursor1>; rel="next"'
        repeat = True
        project_calls = []
        prior_locators = {99: "previous scan"}
        self.github.scan_locators = prior_locators.copy()

        def transport(path, token, *, body=None):
            self.assertIsNone(body)
            if path.startswith("/users/Owner/projectsV2/3/items?"):
                project_calls.append(path)
                if "after=cursor1" in path:
                    return [], cursor if repeat else None
                return [copy.deepcopy(self.transport.item)], cursor
            return self.transport(path, token, body=body)

        self.github.transport = transport
        store = Mock()
        store.known_issue_numbers.return_value = set()
        clients = {20: (self.github, "2026-11-01T00:00:00Z")}
        with redirect_stderr(io.StringIO()):
            failed = collect_in_background(store, clients, [20], threading.Event())
            self.assertEqual(failed.get(timeout=2)[:2], (20, None))
            self.assertIsNone(failed.get(timeout=2))
        self.assertEqual(len(project_calls), 2)
        self.assertIn("after=cursor1", project_calls[1])
        self.assertEqual(self.github.scan_locators, prior_locators)
        self.assertFalse(any("/issues?" in path for path, _, _ in self.transport.calls))

        repeat = False
        recovered = collect_in_background(store, clients, [20], threading.Event())
        self.assertEqual(recovered.get(timeout=2)[:2], (20, [7, 8, 11]))
        self.assertIsNone(recovered.get(timeout=2))
        self.assertEqual(len(project_calls), 4)
        self.assertIn(7, self.github.scan_locators)
        store.enqueue.assert_not_called()

    def test_batch_skips_only_historical_done_without_checkpoint(self):
        self._historical_done()
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()), [8, 11])
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z", {7}), [7, 8, 11])
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z"), [7, 8, 11])

    def test_batch_retains_reopened_recent_or_ambiguous_items(self):
        node = self._historical_done()
        content = self.transport.item["content"]
        for key, value in (("state", "open"), ("updated_at", "2026-11-02T00:00:00Z"),
                           ("closed_at", None), ("created_at", "invalid"), ("node_id", None)):
            old = content[key]
            content[key] = value
            self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()), key)
            content[key] = old
        node["status"]["name"] = "smoke"
        node["status"]["optionId"] = "option-smoke"
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))
        node["status"]["name"] = "done"
        node["status"]["optionId"] = "wrong"
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))

    def test_incomplete_or_duplicate_batch_falls_back_to_full_scan(self):
        node = self._historical_done()
        page = self.transport.batch["data"]["user"]["projectV2"]["items"]
        page["nodes"].append(copy.deepcopy(node))
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))
        page["nodes"].pop()
        page["pageInfo"] = {"hasNextPage": True, "endCursor": None}
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))
        self.transport.batch = None
        self.assertIn(7, self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()))

    def test_done_batch_defers_only_confirmed_limits_before_publishing_candidates(self):
        self._historical_done()
        self.github.scan_locators = {99: "previous scan"}
        for error in (GitHubRequestError("http-429", retry_seconds=30),
                      GitHubRequestError("graphql-rate-limit", retry_seconds=30),
                      GitHubRequestError("rate-deferred", retry_seconds=30),
                      GitHubRequestError("http-403", retry_seconds=30)):
            with self.subTest(category=error.category), patch.object(
                self.github, "_batch_done_items", side_effect=error
            ), redirect_stderr(io.StringIO()) as log:
                with self.assertRaises(GitHubRequestError) as actual:
                    self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set())
                self.assertIs(actual.exception, error)
                self.assertEqual(self.github.scan_locators, {99: "previous scan"})
                self.assertEqual(log.getvalue(), "")
        for error, cause in ((GitHubRequestError("http-403"), "http-403"),
                             (GitHubRequestError("http-5xx", retry_seconds=30), "http-5xx"),
                             (ValueError("private response"), "invalid-data")):
            with self.subTest(cause=cause), patch.object(
                self.github, "_batch_done_items", side_effect=error
            ), redirect_stderr(io.StringIO()) as log:
                candidates = self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set())
                self.assertEqual(candidates, [7, 8, 11])
                self.assertEqual(log.getvalue(), f"FLOW scan: full-read-fallback stage=done-batch cause={cause}\n")

    def test_background_scan_keeps_candidates_unpublished_until_retry_after_expires(self):
        self._historical_done()
        now = 100
        limits = RateLimits(clock=lambda: now, monotonic=lambda: now)
        credential = Credential("fixture", "project-pat")
        original = self.github._batch_done_items
        first = True

        def batch():
            nonlocal first
            if first:
                first = False
                delay = limits.response(credential, "graphql", 429, {"Retry-After": "30"})
                raise GitHubRequestError("http-429", retry_seconds=delay)
            return original()

        store = Mock()
        store.known_issue_numbers.return_value = set()
        other = Mock(scan_locators={}, closed_scan_nodes=set())
        other.reconciliation_candidates.return_value = [12]
        clients = {1: (self.github, "2026-11-01T00:00:00Z"), 2: (other, "unused")}
        stop = threading.Event()

        def scan():
            return collect_in_background(store, clients, [1, 2], stop)

        with patch("agf.controller.reconciliation.rate_limits", limits), patch.object(
            self.github, "_batch_done_items", side_effect=batch
        ) as read, redirect_stderr(io.StringIO()) as log:
            self.assertIsNone(scan().get(timeout=2))
            self.assertIn("FLOW scan: reconciliation-deferred cause=http-429", log.getvalue())
            other.reconciliation_candidates.assert_not_called()
            now = 130
            self.assertIsNone(scan().get(timeout=2))
            read.assert_called_once()
            now = 131
            resumed = scan()
            self.assertEqual(resumed.get(timeout=2)[:2], (1, [8, 11]))
            self.assertEqual(resumed.get(timeout=2)[:2], (2, [12]))
            self.assertIsNone(resumed.get(timeout=2))
            self.assertEqual(read.call_count, 2)
            store.enqueue.assert_not_called()

    def test_batch_consumes_every_page(self):
        node = self._historical_done()
        original = self.transport
        def paginated(path, token, *, body=None):
            if path == "/graphql" and body["query"] == PROJECT_BATCH_QUERY:
                result = copy.deepcopy(original.batch)
                page = result["data"]["user"]["projectV2"]["items"]
                if body["variables"]["after"] is None:
                    page["nodes"] = []
                    page["pageInfo"] = {"hasNextPage": True, "endCursor": "next"}
                else:
                    page["nodes"] = [node]
                return result, None
            return original(path, token, body=body)
        self.github.transport = paginated
        self.assertEqual(self.github.reconciliation_candidates("2026-11-01T00:00:00Z", set()), [8, 11])


    def test_batch_status_field_drift_discards_partial_done_results_without_extra_reads(self):
        node = self._historical_done()
        original = self.transport
        enrolled = "2026-11-01T00:00:00Z"
        for field_changed, expected in ((False, [8, 11]), (True, [7, 8, 11])):
            with self.subTest(field_changed=field_changed):
                requests = []

                def paginated(path, token, *, body=None):
                    if path != "/graphql":
                        self.assertIsNone(body)
                        requests.append(path.split("?")[0])
                        return original(path, token, body=body)
                    self.assertEqual(body["query"], PROJECT_BATCH_QUERY)
                    cursor = body["variables"]["after"]
                    requests.append(cursor)
                    result = copy.deepcopy(original.batch)
                    project = result["data"]["user"]["projectV2"]
                    page = project["items"]
                    if cursor is None:
                        page["nodes"] = [node]
                        page["pageInfo"] = {"hasNextPage": True, "endCursor": "next"}
                    else:
                        self.assertEqual(cursor, "next")
                        page["nodes"] = []
                        if field_changed:
                            project["statusField"]["id"] = "field2"
                    return result, None

                self.github.transport = paginated
                self.assertEqual(self.github.reconciliation_candidates(enrolled, set()), expected)
                self.assertEqual(requests, ["/repos/Owner/Project", "/users/Owner/projectsV2/3/items",
                                            "/repos/Owner/Project/issues", "/repos/Owner/Project/issues",
                                            None, "next"])


class InvocationScopeTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.github = GitHub(repository_id=20, owner="Owner", repository="Project", project_owner="Owner",
                             project_number=3, app_token=lambda: "synthetic-app-token",
                             project_token="synthetic-project-token", transport=self.transport)

    def repo_calls(self):
        return sum(path == "/repos/Owner/Project" for path, _, _ in self.transport.calls)

    def three_reads(self):
        return [self.github.read(20, 7) for _ in range(3)]

    def test_three_same_card_snapshots_cost_21_without_and_19_with_scope(self):
        self.github.read(20, 7)  # Warm the card locator so each snapshot has equal cost.
        self.transport.calls.clear()
        plain = self.three_reads()
        plain_calls = list(self.transport.calls)
        self.assertEqual((len(self.transport.calls), self.repo_calls()), (21, 3))
        self.transport.calls.clear()
        with self.github.invocation_scope():
            scoped = self.three_reads()
        self.assertEqual((len(self.transport.calls), self.repo_calls()), (19, 1))
        self.assertEqual(plain, scoped)
        ordinary_reads = [call for call in plain_calls if call[0] != "/repos/Owner/Project"]
        scoped_reads = [call for call in self.transport.calls if call[0] != "/repos/Owner/Project"]
        self.assertEqual(scoped_reads, ordinary_reads)

    def test_verification_is_not_reused_outside_or_across_scopes(self):
        with self.github.invocation_scope():
            self.github.read(20, 7)
        self.transport.calls.clear()
        self.github.read(20, 7)
        with self.github.invocation_scope():
            self.github.read(20, 7)
        self.assertEqual(self.repo_calls(), 2)

    def test_scope_is_cleared_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.github.invocation_scope():
                self.github.read(20, 7)
                raise RuntimeError("synthetic")
        self.transport.calls.clear()
        self.github.read(20, 7)
        self.assertEqual(self.repo_calls(), 1)

    def test_nested_scope_does_not_inherit_or_leak_verification(self):
        with self.github.invocation_scope():
            self.github.read(20, 7)
            self.transport.calls.clear()
            with self.github.invocation_scope():
                self.github.read(20, 7)
                self.github.read(20, 7)
            self.assertEqual(self.repo_calls(), 1)
            self.github.read(20, 7)
            self.assertEqual(self.repo_calls(), 1)

    def test_bad_identity_fails_closed_and_is_never_cached(self):
        base = self.transport
        bad = [{"id": 21, "full_name": "Owner/Project"}, {"id": 20, "full_name": "Other/Project"}, None]
        for response in bad:
            def transport(path, token, *, body=None, response=response):
                if path == "/repos/Owner/Project":
                    base.calls.append((path, token, body))
                    return response, None
                return base(path, token, body=body)
            self.github.transport = transport
            with self.github.invocation_scope():
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError, "Repository identity changed"):
                        self.github.read(20, 7)
        self.github.transport = base
        base.calls.clear()
        with self.github.invocation_scope():
            self.github.read(20, 7)
        self.assertEqual(self.repo_calls(), 1)

    def test_case_insensitive_name_is_accepted(self):
        base = self.transport
        def transport(path, token, *, body=None):
            if path == "/repos/Owner/Project":
                base.calls.append((path, token, body))
                return {"id": 20, "full_name": "owner/PROJECT"}, None
            return base(path, token, body=body)
        self.github.transport = transport
        with self.github.invocation_scope():
            self.three_reads()
        self.assertEqual(self.repo_calls(), 1)

    def test_reconciliation_keeps_its_own_repository_check(self):
        with self.github.invocation_scope():
            self.github.read(20, 7)
            self.transport.calls.clear()
            self.github.reconciliation_candidates("2026-11-01T00:00:00Z")
        self.assertGreaterEqual(self.repo_calls(), 1)

    def worker(self, store):
        return process_one(store, self.github, enrolled_at="2026-11-01T00:00:00Z", trusted_authors=frozenset({10}))

    def store(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name) / "state.sqlite", clock=lambda: 1000.0)
        store.initialize()
        store.enqueue(20, 7)
        return store

    def test_process_one_status_write_uses_19_calls_for_three_snapshots(self):
        self.github.read(20, 7)
        base = self.transport
        flow = {"id": 77, "user": {"id": 10}, "created_at": "2026-11-03T00:00:00Z",
                "updated_at": "2026-11-03T00:00:00Z",
                "body": "[FLOW]\nRola: Designer\nStan docelowy: audit\nWykonano: Projekt\nNastępny krok: Audyt"}
        def transport(path, token, *, body=None):
            result = base(path, token, body=body)
            if "/issues/7/comments?" in path:
                return [dict(flow)], None
            if body and body.get("query") == STATUS_MUTATION:
                base.status = "audit"
            return result
        self.github.transport = transport
        store = self.store()
        base.calls.clear()
        self.assertEqual(self.worker(store), {"kind": "completed"})
        mutations = [c for c in base.calls if c[0] == "/graphql" and c[2]["query"] == STATUS_MUTATION]
        self.assertEqual(len(mutations), 1)
        self.assertEqual(len(base.calls) - len(mutations), 19)
        self.assertEqual(self.repo_calls(), 1)

    def test_process_one_initial_mismatch_writes_nothing_and_next_run_revalidates(self):
        base = self.transport
        identity = {"id": 99, "full_name": "Owner/Project"}
        def transport(path, token, *, body=None):
            if path == "/repos/Owner/Project":
                base.calls.append((path, token, body))
                return dict(identity), None
            return base(path, token, body=body)
        self.github.transport = transport
        store = self.store()
        result = self.worker(store)
        self.assertEqual(result["kind"], "read-failed")
        self.assertFalse(any(c[0] == "/graphql" and c[2]["query"] == STATUS_MUTATION for c in base.calls))
        self.assertEqual(self.repo_calls(), 1)
        identity["id"] = 20
        base.calls.clear()
        result = process_one(store, self.github, enrolled_at="2026-11-01T00:00:00Z",
                             trusted_authors=frozenset({10}), row=store.get(20, 7))
        self.assertEqual(result, {"kind": "completed"})
        self.assertEqual(self.repo_calls(), 1)

        # The success must not carry over to another generation of the same card.
        identity["full_name"] = "Owner/Replacement"
        store.enqueue(20, 7)
        base.calls.clear()
        self.assertEqual(self.worker(store)["kind"], "read-failed")
        self.assertEqual([path for path, _, _ in base.calls], ["/repos/Owner/Project"])


if __name__ == "__main__":
    unittest.main()
