"""Opt-in polling of trusted branch heads; no webhook payload is executable."""
import os
from request_counts import request_scope
from mvp_rate_limits import rate_limits
import stat
import sys
from pathlib import Path

from agf.deployment.attestation import attest
from agf.deployment.operator_retry import run_authorized
from agf.deployment.dispatch import bootstrap_current_main, dispatch_current
from agf.deployment.client import ProjectExecutor
from agf.deployment.source import branch_head, deployment_checks, deployment_targets, deployment_token_purpose
from agf.deployment.state import DeploymentState
from agf.deployment.worker import reconcile_deployment, validate_unstarted_proof
from mvp_credentials import AppToken
from agf.github.transport import request


def trusted_executor(path):
    """Require a root-owned executable and non-writable, non-symlink parents."""
    if not isinstance(path, str) or not os.path.isabs(path) or os.path.realpath(path) != path:
        raise ValueError('Invalid executor path')
    current = Path(path)
    while True:
        info = os.lstat(current)
        if (info.st_uid != 0 or info.st_mode & 0o022
                or (current == Path(path) and not stat.S_ISREG(info.st_mode))
                or (current != Path(path) and not stat.S_ISDIR(info.st_mode))):
            raise ValueError('Executor path is not root controlled')
        if current.parent == current:
            break
        current = current.parent
    if not os.access(path, os.X_OK):
        raise ValueError('Executor is not executable')
    timeout = 1400 if path == '/usr/local/libexec/agf-controller-executor-client' else 1200
    return ProjectExecutor((path,), timeout=timeout)


def run_deployments(stop, config, private_key, *, transport=request, executor_factory=trusted_executor):
    projects = []
    for project in config['projects']:
        if project.get('deployment_enabled') is True:
            token = AppToken(config['app_id'], config['installation_id'], project['repository_id'], private_key,
                             purpose=deployment_token_purpose(project), transport=transport)
            projects.append((project, token))
    store = DeploymentState(config['deployment_state_path'])
    previous = {}
    while not stop.is_set():
        for project, token in projects:
            _poll_project(stop, config, project, token, store, previous, transport, executor_factory)
        stop.wait(60)


def _poll_project(stop, config, project, token, store, previous, transport, executor_factory):
    targets = deployment_targets(project)
    scope_options = ({'selective_state_path': config['state_path']}
                     if project.get('deployment_promotion_source') == 'selective' else {})
    if project.get('deployment_historical_pin') is not None:
        scope_options['historical_pin'] = project['deployment_historical_pin']
    try:
        executor = executor_factory(project['deployment_executor'])
        unresolved = store.unresolved(project['repository_id'])
        current = store.get(project['repository_id'])
    except Exception:
        key = (project['repository_id'], 'setup')
        if previous.get(key) != 'blocked':
            print('FLOW attention: deployment-blocked repo=' + str(key[0]) + ' target=setup', file=sys.stderr, flush=True)
            previous[key] = 'blocked'
        return
    with request_scope('deployment', project['repository_id']):
        turn = _DeploymentTurn(project, token, transport, store, executor, scope_options)
        guard_path = project.get('deployment_operator_retry_guard')
        if guard_path is not None and unresolved and unresolved['status'] in ('unknown', 'failed'):
            failed = unresolved['status'] == 'failed'

            def operator_attempt(pending, decision):
                return run_authorized(
                    store, pending, decision,
                    lambda candidate: attest(config, candidate, token(), store, transport, recovery=True,
                                             **({'failed': True} if failed else {})),
                    executor_factory(guard_path), 'failed' if failed else 'unknown',
                )
            if turn.handle_operator_retry(unresolved['request'], operator_attempt, failed=failed):
                return
        if not turn.can_continue_after_recovery(unresolved, targets):
            return
        if rate_limits.app_delay():
            return
        if not turn.reservation_cleared(current, targets):
            return
        turn.run_targets(stop, targets, previous)


class _DeploymentTurn:
    """One project poll. Keep token acquisition fresh for every GitHub operation."""

    def __init__(self, project, token, transport, store, executor, scope_options):
        self.project = project
        self.repo_id = project['repository_id']
        self.token = token
        self.transport = transport
        self.store = store
        self.executor = executor
        self.scope_options = scope_options

    def handle_operator_retry(self, pending, operator_attempt, *, failed=False):
        try:
            decision = self.store.pending_operator_retry(pending)
            if decision is None:
                return False
            if rate_limits.app_delay():
                return True
            if failed:
                # The ordinary status of a rolled-back attempt replays its
                # original failed receipt; that is the reason for the decision,
                # not a verdict on it. The guard proof rejects any other receipt,
                # including a real success, so the decision cannot be misused.
                result = operator_attempt(pending, decision)
                print('FLOW deployment: operator-retry-' + result + ' repo=' + str(self.repo_id), flush=True)
                return True
            try:
                reconcile_deployment(self.store, pending, self.executor.status(pending))
                return True
            except Exception:
                # A missing receipt is not a verdict. The one-time decision
                # still requires fresh evidence before it can be consumed.
                result = operator_attempt(pending, decision)
                print('FLOW deployment: operator-retry-' + result + ' repo=' + str(self.repo_id), flush=True)
        except Exception:
            print('FLOW attention: deployment-operator-retry-blocked repo=' + str(self.repo_id), file=sys.stderr, flush=True)
        return True

    def can_continue_after_recovery(self, unresolved, targets):
        """Continue normal verification unless this poll must wait for another cycle."""
        if not unresolved or unresolved['status'] not in ('running', 'unknown'):
            return True
        pending = unresolved['request']
        if pending['target'] not in targets:
            return False
        automatic = (self.project.get('deployment_auto_retry_unstarted') is True
                     and pending['target'] == 'smoke' and unresolved['status'] == 'unknown')
        if automatic:
            try:
                if self.store.automatic_retry_halted(pending):
                    return False
            except Exception:
                return False  # Never retry with an unreadable budget.
        try:
            reconcile_deployment(self.store, pending, self.executor.status(pending))
        except Exception:
            # Without proof the journal still guards normal dispatch.
            if automatic and self._retry_unstarted(pending):
                return False
        return True

    def _retry_unstarted(self, pending):
        try:
            validate_unstarted_proof(pending, self.executor.retry_status(pending))
            retry = self.store.requeue_unstarted(pending, automatic=True)
        except Exception:
            return False
        prefix = 'FLOW attention: deployment-' if retry == 'halted' else 'FLOW deployment: '
        print(prefix + 'automatic-retry-' + retry
              + ' repo=' + str(self.repo_id) + ' target=smoke', flush=True)
        return True

    def reservation_cleared(self, current, targets):
        """Resume a reservation first. Only a verified head change can supersede it."""
        if not current or current['status'] != 'reserved':
            return True
        pending = current['request']
        target = pending['target']
        if target not in targets:
            return False
        try:
            head = branch_head(self.transport, self.token(), self.project['owner'], self.project['repository'], target)
            if head != pending['commit']:
                self.store.transition(pending, 'reserved', 'superseded')
                return True
            if pending['id'] == f"bootstrap-main-{pending['commit']}":
                return self._bootstrap() == 'succeeded'
            return self._dispatch(target) == 'succeeded'
        except Exception:
            print('FLOW attention: deployment-blocked repo=' + str(self.repo_id)
                  + ' target=reservation', file=sys.stderr, flush=True)
            return False

    def _bootstrap(self):
        return bootstrap_current_main(self.transport, self.token(), self.project['owner'], self.project['repository'],
                                      self.repo_id, deployment_checks(self.project, 'main'), self.store, self.executor)

    def _dispatch(self, target):
        return dispatch_current(self.transport, self.token(), self.project['owner'], self.project['repository'],
                                self.repo_id, target, deployment_checks(self.project, target),
                                self.store, self.executor, **self.scope_options)

    def run_targets(self, stop, targets, previous):
        if 'main' in targets:
            try:
                baseline = self._bootstrap()
            except Exception:
                baseline = 'blocked'
            if baseline not in ('succeeded', 'already-initialized'):
                self._report(previous, 'bootstrap', baseline, attention=True)
                return
        for target in targets:
            if stop.is_set():
                break
            try:
                result = self._dispatch(target)
            except Exception:
                result = 'blocked'
            self._report(previous, target, result, attention=result in ('blocked', 'unknown', 'failed', 'running'))
            if result != 'succeeded':
                break

    def _report(self, previous, target, result, *, attention):
        key = (self.repo_id, target)
        if previous.get(key) != result:
            print(('FLOW attention: deployment-' if attention else 'FLOW deployment: ') + result
                  + ' repo=' + str(self.repo_id) + ' target=' + target,
                  file=sys.stderr if attention else sys.stdout, flush=True)
            previous[key] = result
