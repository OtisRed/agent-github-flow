"""Repository-scoped wakeups with a full safety sweep."""
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.admission.service import AdmissionWake, run_admission
from agf.controller.intake import _pr_hint


class WakeTests(unittest.TestCase):
    def test_empty_fleet_cost_and_one_targeted_signal(self):
        from agf.admission.service import AdmissionReader, DependabotGitHub
        calls, readers = [], []
        stop, wake = threading.Event(), AdmissionWake()

        def empty(path, token):
            calls.append(path)
            return [], None

        for repo in range(1, 9):
            name = f"project{repo}"
            reader = AdmissionReader(owner="owner", repository=name, repository_id=repo,
                                     token=lambda: "stub", transport=empty)
            reader.reconcile_merges = lambda: False
            if repo <= 2:
                client = SimpleNamespace(repository_id=repo, owner="owner", repository=name)
                reader.dependabot = DependabotGitHub(client, lambda: "bot", empty), None
            readers.append((reader, frozenset({1})))

        waits = []
        def take(delay):
            waits.append(delay)
            if len(waits) == 2:
                self.assertEqual(len(calls), 8)
                wake.notify_pr(3, 10)
            elif len(waits) == 3:
                stop.set()
            return wake.take(0)

        with patch("agf.admission.service.time.monotonic", return_value=0):
            run_admission(stop, SimpleNamespace(take=take), readers)
        self.assertEqual(waits, [0, 300, 300])
        self.assertEqual(len(calls), 9)
        self.assertIn("/project3/pulls?", calls[-1])

    def test_limit_mid_batch_suspends_and_recovers_full_round(self):
        stop, wake = threading.Event(), AdmissionWake()
        visits, delays = [], []
        def listing(repo):
            visits.append(repo)
            if repo == 2:
                stop.set()
            return []
        def delay():
            return 60 if visits == [1] and not delays else 0
        readers = [(SimpleNamespace(repository_id=i, reconcile_merges=lambda: False,
                    open_pr_numbers=lambda i=i: listing(i)), frozenset()) for i in (1, 2)]
        with patch.object(stop, "wait", side_effect=delays.append), \
                patch("agf.admission.service.rate_limits.app_delay", side_effect=delay):
            run_admission(stop, wake, readers)
        self.assertEqual(delays, [60])
        self.assertEqual(visits, [1, 1, 2])

    def test_duplicates_and_ambiguous_checks(self):
        wake = AdmissionWake()
        for number in (3, 3, 4):
            wake.notify_pr(1, number)
        wake.notify_pr(2, None)
        wake.notify_pr(2, 4)
        self.assertEqual(wake.take(0), {1: {3, 4}, 2: None})
        self.assertEqual(wake.take(0), {})
        check = {"check_run": {"pull_requests": [{"number": 7}]}}
        self.assertEqual(_pr_hint(check, "check_run"), 7)
        check["check_run"]["pull_requests"].append({"number": 4})
        self.assertIsNone(_pr_hint(check, "check_run"))

    def test_start_then_signal_during_work_then_full_recovery(self):
        stop, wake = threading.Event(), AdmissionWake()
        clock, visits = [0], []
        def listing(repo):
            visits.append(repo)
            if len(visits) == 1:
                wake.notify_pr(2, 4)
            if len(visits) == 5:
                stop.set()
            return [3, 4]
        readers = [(SimpleNamespace(repository_id=i, reconcile_merges=lambda: False,
                    open_pr_numbers=lambda i=i: listing(i)), frozenset()) for i in (1, 2)]
        def wait(seconds):
            if not wake.event.is_set():
                clock[0] += seconds
        with patch.object(wake.event, "wait", side_effect=wait), \
                patch("agf.admission.service.time.monotonic", side_effect=lambda: clock[0]), \
                patch("agf.admission.service.admission_step", return_value="pending") as step:
            run_admission(stop, wake, readers)
        self.assertEqual(visits, [1, 2, 2, 1, 2])
        self.assertEqual(clock[0], 300)
        self.assertEqual([c.args[1] for c in step.call_args_list], [3, 4, 3, 4, 4, 3, 4])
