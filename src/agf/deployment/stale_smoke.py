"""Reconcile an obsolete smoke dispatch after independent pre-activation proof."""

import json
import re
from contextlib import closing

from agf.deployment.state import SHA, _request


def supersede_stale_smoke(store, backup, request, sequence, next_head, review, verify_head, observe):
    """Keep the original dispatch and evidence, without issuing any deployment.

    The operator must supply a trusted, read-only observer. It must bind the
    pre-activation failure to the complete dispatch and confirm the baseline
    while holding the project executor lock. The observation context keeps
    that lock until the ledger transaction finishes.
    """
    encoded = _request(request)
    if (request['target'] != 'smoke' or request['id'] != 'smoke-' + request['commit']
            or request['changes'] or type(sequence) is not int or sequence <= 0):
        raise ValueError('Expected an exact smoke dispatch')
    if (not isinstance(next_head, str) or not SHA.fullmatch(next_head)
            or next_head == request['commit']):
        raise ValueError('Expected a different smoke head')
    if not isinstance(review, str) or not re.fullmatch(
            r'https://github[.]com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*#issuecomment-[1-9][0-9]*',
            review):
        raise ValueError('Expected a recorded independent review')
    if store.path.samefile(backup.path) or backup.operator_retry_context(request, backup=True) != sequence:
        raise ValueError('Backup does not contain the exact interrupted dispatch')

    repository_id = request['repository_id']
    baseline = store.last_success(repository_id, 'smoke')
    if (baseline is None or baseline['commit'] in (request['commit'], next_head)
            or baseline != backup.last_success(repository_id, 'smoke')):
        raise ValueError('Expected an independently verifiable smoke baseline')
    if verify_head(next_head) is not True:
        raise ValueError('New smoke head or CI is no longer confirmed')
    with observe(request, baseline) as proof:
        digest = proof.get('evidence') if isinstance(proof, dict) else None
        if (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or proof != {'request': request, 'baseline': baseline, 'sequence': sequence,
                             'status': 'pre-activation-failure', 'evidence': digest}
                or type(proof['sequence']) is not int or _request(proof['request']) != encoded
                or _request(proof['baseline']) != _request(baseline)):
            raise ValueError('Expected exact evidence of a pre-activation failure')
        # Keep network and process observation outside the shared ledger write lock.
        with closing(store._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if store._operator_sequence(db, request, encoded) != sequence:
                raise ValueError('Deployment is no longer eligible for reconciliation')
            db.execute('CREATE TABLE IF NOT EXISTS deployment_stale_smoke ('
                       'sequence INTEGER PRIMARY KEY, repository_id INTEGER NOT NULL,'
                       'request TEXT NOT NULL, baseline TEXT NOT NULL, next_head TEXT NOT NULL,'
                       'evidence TEXT NOT NULL, review TEXT NOT NULL, recorded_at TEXT NOT NULL)')
            db.execute("INSERT INTO deployment_stale_smoke VALUES(?,?,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                       (sequence, repository_id, encoded, _request(baseline), next_head,
                        json.dumps(proof, sort_keys=True), review))
            db.execute("UPDATE deployment SET status='superseded',result='confirmed-pre-activation-failure'"
                       " WHERE sequence=? AND repository_id=? AND request=? AND status='unknown'",
                       (sequence, repository_id, encoded))
            store._invalidate_operator_retry(db, repository_id, request['id'])
    return 'superseded'
