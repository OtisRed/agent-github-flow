"""Nightly promotion on the existing controller host."""
import queue
import sqlite3
from request_counts import request_scope
from mvp_rate_limits import rate_limits
import sys
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from mvp_credentials import AppToken
from agf.github.transport import request
from agf.promotion.prefix_runner import promotion_step
from agf.deployment.state import DeploymentState
from agf.deployment.schedule import trusted_executor
from agf.deployment.worker import _result


def promotion_mode(project):
    """Keep existing enrollment semantics and select one route for the process lifetime."""
    if type(project.get('promotion_enabled', False)) is not bool:
        raise ValueError("Invalid promotion setting")
    mode = project.get('promotion_mode', 'prefix')
    if mode not in ('prefix', 'paused', 'selective'):
        raise ValueError("Invalid promotion mode")
    return mode if project.get('promotion_enabled') is True else 'paused'


@contextmanager
def _deployed_main_guard(config, project):
    store = DeploymentState(config['deployment_state_path'])
    repository_id = project['repository_id']
    with store.promotion_guard(repository_id) as ready:
        def guarded_ready(sha):
            if not ready(sha):
                return False
            previous = store.last_success(repository_id, 'main')
            if previous is None or previous['commit'] != sha:
                return False
            try:
                executor = trusted_executor(project['deployment_executor'])
                return _result(previous, executor.status(previous)) == 'succeeded'
            except Exception:
                return False
        guarded_ready.capture = ready.capture
        yield guarded_ready


def run_promotions(stop, config, private_key, *, transport=request, quickfix_queue=None,
                   selective_step=None, selective_retry_due=None):
    """Dispatch nightly and quickfix work through the same selected route."""
    projects = {}
    for project in config['projects']:
        mode = promotion_mode(project)
        if mode == 'paused':
            continue
        repository_id = project['repository_id']
        if repository_id in projects:
            raise ValueError("Duplicate promotion repository")
        token = None
        if mode == 'prefix' or callable(selective_step):
            token = AppToken(config['app_id'], config['installation_id'], repository_id, private_key,
                             purpose='selective_promotion' if mode == 'selective' else 'promotion',
                             transport=transport)
        projects[repository_id] = (project, mode, token)
    zone = ZoneInfo('Europe/Warsaw')
    previous = {}
    requested = set()
    while not stop.is_set():
        now = datetime.now(zone)
        nightly = 3 <= now.hour < 5
        if quickfix_queue is not None:
            while True:
                try:
                    repository_id = quickfix_queue.get_nowait()
                    if repository_id in projects:
                        requested.add(repository_id)
                except queue.Empty:
                    break
        due = set()
        if callable(selective_retry_due):
            for repository_id, (project, mode, _) in projects.items():
                if mode == 'selective' and (project.get('selective_sync_enabled') is True
                                            or project.get('promotion_notice_since') is not None):
                    try:
                        if selective_retry_due(project):
                            due.add(repository_id)
                    except (OSError, ValueError, sqlite3.Error):
                        print(f'FLOW attention: promotion-retry-read-failed repo={repository_id}',
                              file=sys.stderr, flush=True)
        if nightly or requested or due:
            for repository_id, (project, mode, token) in projects.items():
                if stop.is_set():
                    break
                if rate_limits.app_delay():
                    break  # keep queued quickfix requests, re-evaluate the nightly window
                if not nightly and repository_id not in requested and repository_id not in due:
                    continue
                with request_scope('promotion', repository_id):
                    try:
                        if mode == 'selective':
                            if token is None:
                                result = 'selective-unavailable'
                            elif repository_id in due:
                                result = selective_step(transport, token(), project, retry_only=True)
                            elif project.get('deployment_guarded') is True:
                                result = selective_step(transport, token(), project,
                                                        deployment_guard=lambda: _deployed_main_guard(config, project))
                            else:
                                result = selective_step(transport, token(), project)
                        elif project.get('deployment_guarded') is True:
                            with _deployed_main_guard(config, project) as guarded_ready:
                                result = promotion_step(transport, token(), project['owner'], project['repository'], deployment_ready=guarded_ready)
                        else:
                            result = promotion_step(transport, token(), project['owner'], project['repository'])
                    except Exception:
                        result = 'failed'
                if repository_id not in due and ((mode == 'selective' and result == 'merged') or result not in (
                        'branch-created', 'pull-request-created', 'waiting-checks', 'changed', 'merged', 'unknown',
                        'notice-pending', 'notice-retry')):
                    requested.discard(repository_id)
                if previous.get(project['repository_id']) != result:
                    alert = result in ('failed', 'protection-required', 'blocked', 'deployment-blocked',
                                       'selective-unavailable', 'selective-ledger-migration-required',
                                       'forward-sync-required', 'forward-sync-blocked', 'forward-sync-exhausted',
                                       'unknown', 'notice-pending', 'notice-exhausted')
                    print(('FLOW attention: promotion-' if alert else 'FLOW promotion: ') + result
                          + ' repo=' + str(project['repository_id']),
                          file=sys.stderr if alert else sys.stdout, flush=True)
                    previous[project['repository_id']] = result
        else:
            for repository_id, result in previous.items():
                if result in ('branch-created', 'pull-request-created', 'waiting-checks', 'changed'):
                    print('FLOW attention: promotion-incomplete repo=' + str(repository_id), file=sys.stderr, flush=True)
            previous.clear()
        stop.wait(60)
