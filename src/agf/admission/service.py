"""Optional central PR admission worker; disabled unless explicitly configured."""

import sys
import threading
from request_counts import request_scope
from mvp_rate_limits import rate_limits
import time
from pathlib import Path

from mvp_credentials import AppToken
from agf.github.transport import request
from agf.admission.github import AdmissionReader
from agf.admission.journal import CiRetryJournal, MergeJournal
from agf.admission.runner import admission_step
from agf.dependabot.github import DependabotGitHub
from agf.dependabot.intake import intake_step
from agf.dependabot.journal import DependabotJournal


def build_readers(config, private_key, *, transport=request, store=None, clients=None):
    readers = []
    ci_retry_journal = CiRetryJournal(store) if store is not None else None
    if ci_retry_journal is not None:
        ci_retry_journal.initialize()
    for project in config["projects"]:
        if project.get("admission_enabled") is not True:
            continue
        repository_id = project["repository_id"]
        token = AppToken(config["app_id"], config["installation_id"], repository_id, private_key,
                         purpose="admission", transport=transport)
        tests = tuple((x["context"], x["app_id"]) for x in project["admission_tests"])
        reader = AdmissionReader(owner=project["owner"], repository=project["repository"],
                                 repository_id=repository_id, token=token, transport=transport,
                                 admission=("flow-admission", config["app_id"]), required_tests=tests,
                                 journal=MergeJournal(Path(config["state_path"]).parent, repository_id),
                                 workflow=project.get("admission_workflow", "ci.yml"),
                                 gate_job=project.get("admission_gate_job", "verify"),
                                 workflow_event=project.get("admission_workflow_event", "pull_request"),
                                 sync_bot_id=project.get("admission_sync_bot_id"),
                                 sync_tree_preserving=project.get("selective_sync_enabled") is True,
                                 ci_retry_journal=ci_retry_journal,
                                 retry_targets=project.get("admission_retry_targets"))
        if project.get("dependabot_enabled") is True:
            if store is None or clients is None or repository_id not in clients:
                raise ValueError("Dependabot requires the status owner and journal")
            journal = DependabotJournal(store)
            journal.initialize()
            bot_token = AppToken(config["app_id"], config["installation_id"], repository_id, private_key,
                                 purpose="dependabot", transport=transport)
            reader.dependabot = (DependabotGitHub(clients[repository_id][0], bot_token, transport), journal)
        readers.append((reader, frozenset(project["trusted_author_ids"])))
    return readers


def _intake_and_list(reader, retry):
    """Reuse only a validated inventory that predates no intake attempt."""
    gateway, journal = reader.dependabot
    if gateway.repository_id != reader.repository_id:
        raise ValueError("Mismatched intake repository")
    rows = reader.open_pulls(all_bases=True)
    for number in gateway.candidates(rows):
        key = (reader.repository_id, number)
        if time.monotonic() < retry.get(key, 0):
            continue
        try:
            result = intake_step(gateway, journal, f"{gateway.client.owner}/{gateway.client.repository}",
                                 reader.repository_id, number)
        except Exception:
            result = "failed"
        if result in ("creation-unconfirmed", "issue-mismatch", "ambiguous", "pr-changed", "failed"):
            print(f"FLOW attention: dependabot-{result} repo={reader.repository_id} pr={number}",
                  file=sys.stderr, flush=True)
            retry[key] = time.monotonic() + 300
        else:
            retry.pop(key, None)
        # One intake per pass. Even an uncertain result invalidates the list.
        return None
    return [pr["number"] for pr in rows if not pr["draft"] and pr["base"]["ref"] == "smoke"]


class AdmissionWake:
    """Coalesce signed hints. A full repository hint supersedes PR numbers."""
    def __init__(self):
        self.event = threading.Event()
        self.pending = {}
        self.lock = threading.Lock()

    def __call__(self):
        self.set()

    def set(self):
        self.event.set()

    def notify_pr(self, repo, number):
        with self.lock:
            numbers = self.pending.setdefault(repo, set())
            if number is None or (numbers is not None and len(numbers) >= 100):
                self.pending[repo] = None
            elif numbers is not None:
                numbers.add(number)
            self.event.set()

    def take(self, timeout):
        self.event.wait(timeout)
        with self.lock:
            batch, self.pending = self.pending, {}
            self.event.clear()
            return batch


def run_admission(stop, wake, readers):
    """Rescan open PRs on startup, wakeups and a bounded periodic fallback."""
    reported = {}
    dependabot_retry = {}
    deadline = 0
    while not stop.is_set():
        delay = rate_limits.app_delay()
        if delay:
            # A limit can interrupt an earlier batch. Recover all open PRs.
            deadline = 0
            stop.wait(delay)
            continue
        batch = wake.take(max(0, deadline - time.monotonic()))
        full = time.monotonic() >= deadline
        for reader, authors in readers:
            if not full and reader.repository_id not in batch:
                continue
            targets = None if full else batch[reader.repository_id]
            if stop.is_set():
                break
            if rate_limits.app_delay():
                break
            inventory = None
            if getattr(reader, "dependabot", None):
                with request_scope("dependabot", reader.repository_id):
                    try:
                        inventory = _intake_and_list(reader, dependabot_retry)
                    except Exception:
                        print("FLOW attention: dependabot-failed", file=sys.stderr, flush=True)
            if rate_limits.app_delay():
                break
            with request_scope('admission', reader.repository_id):
                try:
                    uncertain = reader.reconcile_merges()
                    if uncertain and not reported.get((reader.repository_id, "uncertain")):
                        print("FLOW attention: admission-merge-uncertain", file=sys.stderr, flush=True)
                    reported[(reader.repository_id, "uncertain")] = bool(uncertain)
                    numbers = reader.open_pr_numbers() if inventory is None else inventory
                except Exception:
                    print("FLOW attention: admission-list-failed", file=sys.stderr, flush=True)
                    continue
                for number in numbers:
                    if targets is not None and number not in targets:
                        continue
                    if stop.is_set() or rate_limits.app_delay():
                        break
                    try:
                        result = admission_step(reader, number, authors)
                        if result in ("tests-not-green", "sync-verified"):
                            reader.rerun_blocked_ci(number)
                        if result in ("protection-unverified", "checks-or-protection-changed"):
                            print("FLOW attention: admission-" + result, file=sys.stderr, flush=True)
                    except FileExistsError:
                        if not reported.get((reader.repository_id, "uncertain")):
                            print("FLOW attention: admission-merge-uncertain", file=sys.stderr, flush=True)
                        reported[(reader.repository_id, "uncertain")] = True
                    except Exception:
                        print("FLOW attention: admission-failed", file=sys.stderr, flush=True)
        if rate_limits.app_delay():
            deadline = 0
        elif full:
            deadline = time.monotonic() + 300
