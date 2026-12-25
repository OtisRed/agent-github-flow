"""Derive and dispatch one current trusted-branch deployment."""
from agf.deployment.source import (branch_head, promoted_scope, verify_ci_after_observed_head,
                                   verify_head_and_ci)
from agf.deployment.worker import run_deployment_once
from agf.deployment.worker import _result


def bootstrap_current_main(transport, token, owner, repository, repository_id, required, store, execute):
    """Record a baseline only after CI and the project attest the same live SHA."""
    if store.last_success(repository_id, 'main') is not None:
        return 'already-initialized'
    if store.has_uncertain(repository_id):
        return 'blocked'
    current = store.get(repository_id)
    commit = branch_head(transport, token, owner, repository, 'main')
    request = {'id': f'bootstrap-main-{commit}', 'repository_id': repository_id,
               'target': 'main', 'commit': commit, 'changes': []}
    if current is not None and current['status'] == 'reserved' and current['request'] != request:
        return 'blocked'
    if not verify_head_and_ci(transport, token, owner, repository, 'main', commit, required):
        return 'not-verified'
    if not callable(getattr(execute, 'status', None)) or _result(request, execute.status(request)) != 'succeeded':
        return 'not-verified'
    if not verify_head_and_ci(transport, token, owner, repository, 'main', commit, required):
        return 'not-verified'
    if store.reserve(request) != 'reserved':
        return 'blocked'
    store.transition(request, 'reserved', 'running')
    store.transition(request, 'running', 'succeeded')
    return 'succeeded'


def dispatch_current(transport, token, owner, repository, repository_id, target, required, store, execute,
                     *, selective_state_path=None, historical_pin=None):
    commit = branch_head(transport, token, owner, repository, target)
    if store.has_uncertain(repository_id):
        return 'blocked'
    latest = store.get(repository_id)
    previous = store.last_success(repository_id, target)
    if previous and previous['commit'] == commit:
        if latest and latest['status'] not in ('succeeded', 'superseded'):
            return 'blocked'
        # Reuse this call's branch observation; CI and the final branch read stay fresh.
        if not verify_ci_after_observed_head(transport, token, owner, repository, target, commit, required):
            return 'not-verified'
        try:
            if not callable(getattr(execute, 'status', None)) or _result(previous, execute.status(previous)) != 'succeeded':
                raise ValueError('Runtime version unavailable')
        except Exception:
            store.transition(previous, 'succeeded', 'unknown', 'runtime-unconfirmed')
            return 'unknown'
        return 'succeeded'
    def main_scope():
        return promoted_scope(transport, token, owner, repository, repository_id, commit, store,
                              selective_state_path=selective_state_path, historical_pin=historical_pin)

    scope = main_scope() if target == 'main' else {'changes': [], 'commits': []}
    request = {'id': f'{target}-{commit}', 'repository_id': repository_id, 'target': target,
               'commit': commit, 'changes': scope['changes']}

    def verify(candidate):
        if not verify_head_and_ci(transport, token, owner, repository, target, candidate['commit'], required):
            return False
        if target == 'main':
            try:
                return main_scope() == scope
            except ValueError:
                return False
        return True

    return run_deployment_once(store, request, verify, execute)
