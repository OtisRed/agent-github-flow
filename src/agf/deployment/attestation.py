"""Recheck an in-flight deployment against AGF's GitHub evidence.

The project calls this as the existing controller identity. The helper returns
only a boolean, never an installation token or executable migration payload.
"""
import json
import sys

from agf.deployment.source import deployment_checks, deployment_targets, deployment_token_purpose, promoted_scope, verify_head_and_ci
from agf.deployment.state import DeploymentState, _request
from mvp_credentials import AppToken, read_private_file
from agf.github.transport import request as github_request


def attest(config, candidate, token, store, transport=github_request, *, recovery=False, failed=False):
    # failed=True is only for the operator decision on a rolled-back attempt.
    if type(recovery) is not bool or type(failed) is not bool or (failed and not recovery):
        raise ValueError('Invalid attestation purpose')
    normalized = json.loads(_request(candidate))
    matches = [project for project in config['projects']
               if project.get('repository_id') == normalized['repository_id']
               and project.get('deployment_enabled') is True]
    if len(matches) != 1:
        return False
    project = matches[0]
    if normalized['target'] not in deployment_targets(project):
        return False
    attempt = store.get_attempt(normalized)
    allowed = ('failed',) if failed else ('running', 'unknown') if recovery else ('running',)
    if not attempt or attempt['request'] != normalized or attempt['status'] not in allowed:
        return False
    required = deployment_checks(project, normalized['target'])
    if not verify_head_and_ci(transport, token, project['owner'], project['repository'],
                              normalized['target'], normalized['commit'], required):
        return False
    if normalized['target'] == 'smoke':
        return normalized['changes'] == []
    state_path = config['state_path'] if project.get('deployment_promotion_source') == 'selective' else None
    scope = promoted_scope(transport, token, project['owner'], project['repository'],
                           normalized['repository_id'], normalized['commit'], store,
                           selective_state_path=state_path, historical_pin=project.get('deployment_historical_pin'))
    return scope['changes'] == normalized['changes']


def main():
    from agf.controller.service import validate_config
    if len(sys.argv) != 2:
        raise ValueError('Missing controller configuration')
    with open(sys.argv[1], encoding='utf8') as source:
        config = validate_config(json.load(source))
    raw = sys.stdin.buffer.read(65537)
    if len(raw) > 65536:
        raise ValueError('Oversized request')
    candidate = json.loads(raw)
    if isinstance(candidate, dict) and candidate.get('purpose') == 'retry-in-flight':
        # Strictly read-only ledger lookup: no GitHub call, no private key read.
        if set(candidate) != {'purpose', 'request'}:
            raise ValueError('Invalid attestation purpose')
        normalized = json.loads(_request(candidate['request']))
        in_flight = DeploymentState(config['deployment_state_path']).operator_retry_in_flight(normalized)
        if type(in_flight) is not bool:
            raise ValueError('Invalid in-flight lookup')
        print(json.dumps({'in_flight': in_flight}, separators=(',', ':')))
        return
    recovery = False
    retry_proof = None
    if isinstance(candidate, dict) and set(candidate) == {'purpose', 'request', 'proof'}:
        if candidate['purpose'] != 'operator-retry' or not isinstance(candidate['proof'], dict):
            raise ValueError('Invalid operator retry attestation')
        retry_proof = candidate['proof']
        candidate = candidate['request']
    elif isinstance(candidate, dict) and set(candidate) == {'purpose', 'request'}:
        if candidate['purpose'] != 'recovery':
            raise ValueError('Invalid attestation purpose')
        recovery = True
        candidate = candidate['request']
    normalized = json.loads(_request(candidate))
    project = next((p for p in config['projects'] if p.get('repository_id') == normalized['repository_id']), {})
    purpose = deployment_token_purpose(project)
    token = AppToken(config['app_id'], config['installation_id'], normalized['repository_id'],
                     read_private_file(config['app_key_path']), purpose=purpose)
    store = DeploymentState(config['deployment_state_path'])
    ok = attest(config, normalized, token(), store, recovery=recovery)
    if retry_proof is not None:
        ok = ok and store.operator_retry_started(normalized, retry_proof)
    print(json.dumps({'confirmed': ok}, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Do not leak credentials, response bodies or path details.
        sys.exit(1)
