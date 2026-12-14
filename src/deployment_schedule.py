"""Opt-in polling of trusted branch heads; no webhook payload is executable."""
import os
import stat
import sys
from pathlib import Path

from deployment_dispatch import bootstrap_current_main, dispatch_current
from deployment_executor import ProjectExecutor
from deployment_source import branch_head, deployment_checks, deployment_targets
from deployment_state import DeploymentState
from deployment_worker import reconcile_deployment, validate_unstarted_proof
from mvp_credentials import AppToken
from mvp_github import request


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
                             purpose='deployment', transport=transport)
            projects.append((project, token))
    store = DeploymentState(config['deployment_state_path'])
    previous = {}
    while not stop.is_set():
        for project, token in projects:
            targets = deployment_targets(project)
            scope_options = ({'selective_state_path': config['state_path']}
                             if project.get('deployment_promotion_source') == 'selective' else {})
            try:
                executor = executor_factory(project['deployment_executor'])
                unresolved = store.unresolved(project['repository_id'])
                current = store.get(project['repository_id'])
            except Exception:
                key = (project['repository_id'], 'setup')
                if previous.get(key) != 'blocked':
                    print('FLOW attention: deployment-blocked repo=' + str(key[0]) + ' target=setup', file=sys.stderr, flush=True)
                    previous[key] = 'blocked'
                continue
            if unresolved and unresolved['status'] in ('running', 'unknown'):
                pending = unresolved['request']
                if pending['target'] not in targets:
                    continue
                automatic_retry = (project.get('deployment_auto_retry_unstarted') is True
                                   and pending['target'] == 'smoke' and unresolved['status'] == 'unknown')
                if automatic_retry:
                    try:
                        if store.automatic_retry_halted(pending):
                            continue
                    except Exception:
                        continue  # An unreadable budget never permits an automatic requeue.
                try:
                    reconcile_deployment(store, pending, executor.status(pending))
                except Exception:
                    if automatic_retry:
                        try:
                            validate_unstarted_proof(pending, executor.retry_status(pending))
                            retry = store.requeue_unstarted(pending, automatic=True)
                        except Exception:
                            pass  # Missing or mismatched proof leaves the request unresolved.
                        else:
                            prefix = 'FLOW attention: deployment-' if retry == 'halted' else 'FLOW deployment: '
                            print(prefix + 'automatic-retry-' + retry
                                  + ' repo=' + str(project['repository_id']) + ' target=smoke', flush=True)
                            continue  # Let the normal verification run in the next cycle.
            # A reservation has not dispatched any project command. After a
            # restart, either retry its still-current target first, or retire
            # it when the trusted branch has moved. Never discard it merely
            # because GitHub is unavailable or CI cannot be checked.
            if current and current['status'] == 'reserved':
                pending = current['request']
                if pending['target'] not in targets:
                    continue
                try:
                    head = branch_head(transport, token(), project['owner'], project['repository'], pending['target'])
                    if head != pending['commit']:
                        store.transition(pending, 'reserved', 'superseded')
                    elif pending['id'] == f"bootstrap-main-{pending['commit']}":
                        result = bootstrap_current_main(transport, token(), project['owner'], project['repository'],
                                                        project['repository_id'], deployment_checks(project, 'main'),
                                                        store, executor)
                        if result != 'succeeded':
                            continue
                    else:
                        result = dispatch_current(transport, token(), project['owner'], project['repository'],
                                                  project['repository_id'], pending['target'],
                                                  deployment_checks(project, pending['target']), store, executor,
                                                  **scope_options)
                        if result != 'succeeded':
                            continue
                except Exception:
                    print('FLOW attention: deployment-blocked repo=' + str(project['repository_id'])
                          + ' target=reservation', file=sys.stderr, flush=True)
                    continue
            if 'main' in targets:
                try:
                    baseline = bootstrap_current_main(transport, token(), project['owner'], project['repository'],
                                                      project['repository_id'], deployment_checks(project, 'main'),
                                                      store, executor)
                except Exception:
                    baseline = 'blocked'
                if baseline not in ('succeeded', 'already-initialized'):
                    key = (project['repository_id'], 'bootstrap')
                    if previous.get(key) != baseline:
                        print('FLOW attention: deployment-' + baseline + ' repo=' + str(key[0]) + ' target=bootstrap', file=sys.stderr, flush=True)
                        previous[key] = baseline
                    continue
            for target in targets:
                if stop.is_set():
                    break
                try:
                    result = dispatch_current(transport, token(), project['owner'], project['repository'],
                                              project['repository_id'], target, deployment_checks(project, target),
                                              store, executor, **scope_options)
                except Exception:
                    result = 'blocked'
                key = (project['repository_id'], target)
                if previous.get(key) != result:
                    attention = result in ('blocked', 'unknown', 'failed', 'running')
                    print(('FLOW attention: deployment-' if attention else 'FLOW deployment: ') + result
                          + ' repo=' + str(key[0]) + ' target=' + target,
                          file=sys.stderr if attention else sys.stdout, flush=True)
                    previous[key] = result
                if result != 'succeeded':
                    break
        stop.wait(60)
