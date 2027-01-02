"""Authorize one explicit recovery of an unresolved or rolled-back production deployment.

Route 'unknown' keeps the original code-only proof. Route 'failed' requires the
executor's root-owned failed receipt, a confirmed rollback to the pinned
baseline and the same baseline as the ledger's last successful main.
"""
import argparse
import json
import re
from pathlib import Path

from agf.deployment.attestation import attest
from agf.deployment.config import POSTGRES_FLAG, read_config
from agf.deployment.state import DeploymentState, SHA, _request
from agf.deployment.worker import execute_started
from mvp_credentials import AppToken, read_private_file
from agf.deployment.source import deployment_token_purpose


PROOF_STATUS = {'unknown': 'code-only-repeatable', 'failed': 'rolled-back-repeatable'}


def _proof(request, proof, baseline, previous='unknown'):
    return (isinstance(proof, dict) and set(proof) == {'request', 'status', 'baseline', 'evidence'}
            and _request(proof['request']) == _request(request) and proof['status'] == PROOF_STATUS[previous]
            and isinstance(proof['baseline'], str) and SHA.fullmatch(proof['baseline'])
            and baseline is not None and proof['baseline'] == baseline['commit']
            and proof['baseline'] != request['commit']
            and isinstance(proof['evidence'], str) and re.fullmatch(r'[0-9a-f]{64}', proof['evidence']))


def authorize(store, backup, repository_id, attempt_id, approval, verify, guard):
    if not isinstance(approval, str) or not re.fullmatch(
            r'https://github[.]com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*#issuecomment-[1-9][0-9]*', approval):
        raise ValueError('A recorded owner decision is required')
    pending = store.unresolved(repository_id)
    if pending is None:
        raise ValueError('No deployment to recover')
    request = pending['request']
    previous = pending['status']
    if (previous not in PROOF_STATUS or request['id'] != attempt_id or request['target'] != 'main'
            or request['id'] != 'main-' + request['commit'] or store.path.samefile(backup.path)):
        raise ValueError('No distinct backup for the exact unresolved production deployment')
    sequence = store.operator_retry_context(request, previous=previous)
    if sequence is None or backup.operator_retry_context(request, backup=True, previous=previous) != sequence:
        raise ValueError('Backup does not contain the exact unresolved deployment')
    proof = guard.operator_retry_proof(request)
    if (not _proof(request, proof, store.last_success(repository_id, 'main'), previous)
            or verify(request) is not True):
        raise ValueError('Deployment, scope or current runtime is no longer confirmed')
    store.authorize_operator_retry(request, sequence, proof, approval, str(backup.path), previous=previous)


def run_authorized(store, request, decision, verify, guard, previous='unknown'):
    sequence, saved = decision
    proof = guard.operator_retry_proof(request)
    if (proof != saved or not _proof(request, proof, store.last_success(request['repository_id'], 'main'), previous)
            or verify(request) is not True):
        store.finish_operator_retry(request, sequence, saved, start=False)
        return 'invalidated'
    store.finish_operator_retry(request, sequence, saved, start=True)
    # This separate entry point must recheck the same proof under the project's
    # deployment lock before any side effect. Never fall back to ordinary deploy.
    return execute_started(store, request, lambda current: guard.operator_retry_deploy(current, saved))


def main():
    from agf.deployment.schedule import trusted_executor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    parser.add_argument('repository_id', type=int)
    parser.add_argument('attempt_id')
    parser.add_argument('--approval', required=True, help='Link to the recorded owner decision')
    parser.add_argument('--backup', required=True, type=Path, help='Private verified copy of the deployment ledger')
    parser.add_argument(POSTGRES_FLAG, action='store_true', help='Validate the active PostgreSQL profile')
    args = parser.parse_args()
    try:
        config = read_config(args.config, postgres_release=args.postgres_release)
        project, = [p for p in config['projects'] if p['repository_id'] == args.repository_id]
        guard = trusted_executor(project['deployment_operator_retry_guard'])
        store = DeploymentState(config['deployment_state_path'])
        token = AppToken(config['app_id'], config['installation_id'], args.repository_id,
                         read_private_file(config['app_key_path']), purpose=deployment_token_purpose(project))
        failed = (store.unresolved(args.repository_id) or {}).get('status') == 'failed'
        authorize(store, DeploymentState(args.backup), args.repository_id, args.attempt_id, args.approval,
                  lambda request: attest(config, request, token(), store, recovery=True, **({'failed': True} if failed else {})),
                  guard)
    except Exception:
        parser.exit(1, 'Operator retry was not authorized. Check the decision, backup, current CI and project proof.\n')
    print(json.dumps({'id': args.attempt_id, 'status': 'authorized'}, separators=(',', ':')))
