"""Verify a narrowly pinned historical promotion against live GitHub evidence."""

from agf.deployment.source import SHA, branch_head, pull_request_merge_oid
from agf.issues.decision import _date
from agf.promotion.github import _pages, _merged_sources


def validate_historical_pin(pin):
    keys = {'main', 'base', 'candidate', 'tree', 'issue', 'cycle', 'source_pr', 'source', 'promotion_pr'}
    if not isinstance(pin, dict) or set(pin) != keys:
        raise ValueError('Invalid historical deployment pin')
    if any(not isinstance(pin[k], str) or not SHA.fullmatch(pin[k]) for k in ('main', 'base', 'candidate', 'tree', 'source')):
        raise ValueError('Invalid historical commit')
    if any(type(pin[k]) is not int or pin[k] <= 0 for k in ('issue', 'cycle', 'source_pr', 'promotion_pr')):
        raise ValueError('Invalid historical identity')
    return pin


def historical_scope(transport, token, owner, repository, repository_id, commit, pin):
    validate_historical_pin(pin)
    if commit != pin['main']:
        raise ValueError('Historical main changed')
    root = f'/repos/{owner}/{repository}'
    def fetch(path):
        return transport(root + '/' + path, token)[0]
    def resolve(number):
        return pull_request_merge_oid(transport, token, owner, repository, number)
    if transport(root, token)[0].get('id') != repository_id or branch_head(transport, token, owner, repository, 'main') != commit:
        raise ValueError('Historical repository or head changed')
    issue = fetch(f"issues/{pin['issue']}")
    if issue.get('number') != pin['issue'] or issue.get('state') != 'closed' or issue.get('state_reason') != 'completed' or 'pull_request' in issue:
        raise ValueError('Historical issue is not completed')
    events = [e for e in _pages(fetch, f"issues/{pin['issue']}/events") if e['event'] in ('closed', 'reopened')]
    if not events or len({e['id'] for e in events}) != len(events):
        raise ValueError('Historical cycle unavailable')
    events.sort(key=lambda e: (_date(e['created_at']), e['id']))
    if events[-1]['event'] != 'closed' or events[-1]['id'] != pin['cycle']:
        raise ValueError('Historical cycle changed')
    reopened = next((e for e in reversed(events[:-1]) if e['event'] == 'reopened'), None)
    start = _date(reopened['created_at'] if reopened else issue['created_at'])
    end = min(_date(issue['closed_at']), _date(events[-1]['created_at']))
    sources = _merged_sources(fetch, {pin['issue']: (start, end)}, repository_id, resolve)
    if sources != {pin['source_pr']: (pin['issue'], pin['source'])}:
        raise ValueError('Historical source set changed')
    smoke = branch_head(transport, token, owner, repository, 'smoke')
    ancestry = fetch('compare/' + pin['source'] + '...' + smoke + '?per_page=1')
    if ancestry.get('merge_base_commit', {}).get('sha') != pin['source']:
        raise ValueError('Historical source is not on smoke')
    promotion = fetch(f"pulls/{pin['promotion_pr']}")
    base, head = promotion['base'], promotion['head']
    if (promotion.get('number') != pin['promotion_pr'] or promotion.get('merged') is not True
            or base['ref'] != 'main' or base['repo']['id'] != repository_id or base['sha'] != pin['base']
            or head['repo']['id'] != repository_id or head['sha'] != pin['candidate']
            or _date(promotion['merged_at']) < end or resolve(pin['promotion_pr']) != commit):
        raise ValueError('Historical promotion changed')
    main = fetch('git/commits/' + commit)
    candidate = fetch('git/commits/' + pin['candidate'])
    source = fetch('git/commits/' + pin['source'])
    if (main['sha'] != commit or [p['sha'] for p in main['parents']] != [pin['base'], pin['candidate']]
            or main['tree']['sha'] != pin['tree'] or candidate['sha'] != pin['candidate']
            or [p['sha'] for p in candidate['parents']] != [pin['base']] or candidate['tree']['sha'] != pin['tree']):
        raise ValueError('Historical commit or tree changed')
    if source.get('sha') != pin['source'] or len(source.get('parents', [])) != 2:
        raise ValueError('Historical source is not a merge')
    source_base = source['parents'][0].get('sha')
    if not isinstance(source_base, str) or not SHA.fullmatch(source_base):
        raise ValueError('Invalid historical source base')
    files = list(_pages(fetch, f"pulls/{pin['source_pr']}/files"))
    comparison = fetch('compare/' + pin['base'] + '...' + pin['candidate'] + '?per_page=100')
    candidate_files = comparison.get('files')
    def identity(items):
        if not isinstance(items, list) or not items or len(items) >= 100:
            raise ValueError('Historical file inventory incomplete')
        result = [(f.get('filename'), f.get('status'), f.get('sha')) for f in items]
        if any(not isinstance(n, str) or not n or s != 'modified' or not isinstance(sha, str)
               or not SHA.fullmatch(sha) for n, s, sha in result) or len({x[0] for x in result}) != len(result):
            raise ValueError('Invalid historical file inventory')
        return sorted(result)
    if comparison.get('status') != 'ahead' or identity(files) != identity(candidate_files):
        raise ValueError('Historical promoted files differ from source')
    def tree_entries(ref):
        commit_row = fetch('git/commits/' + ref)
        tree_sha = commit_row.get('tree', {}).get('sha', '')
        if commit_row.get('sha') != ref or not isinstance(tree_sha, str) or not SHA.fullmatch(tree_sha):
            raise ValueError('Historical tree unavailable')
        result = fetch('git/trees/' + tree_sha + '?recursive=1')
        if result.get('sha') != tree_sha or result.get('truncated') is not False or not isinstance(result.get('tree'), list):
            raise ValueError('Historical tree incomplete')
        entries = result['tree']
        if len({item['path'] for item in entries}) != len(entries):
            raise ValueError('Historical tree contains duplicate paths')
        return {item['path']: (item.get('type'), item.get('mode'), item.get('sha')) for item in entries}
    source_before, candidate_before, source_after, candidate_after = (
        tree_entries(ref) for ref in (source_base, pin['base'], pin['source'], pin['candidate']))
    for path, _, expected in identity(files):
        before = source_before.get(path)
        after = source_after.get(path)
        if (before is None or before[0] != 'blob' or before[1] not in ('100644', '100755')
                or not isinstance(before[2], str) or not SHA.fullmatch(before[2])
                or before != candidate_before.get(path) or after is None or after[0] != 'blob'
                or after[1] not in ('100644', '100755') or after[2] != expected or after != candidate_after.get(path)):
            raise ValueError('Historical source and candidate changes differ')
    final_events = [e for e in _pages(fetch, f"issues/{pin['issue']}/events") if e['event'] in ('closed', 'reopened')]
    final_events.sort(key=lambda e: (_date(e['created_at']), e['id']))
    if (branch_head(transport, token, owner, repository, 'main') != commit
            or branch_head(transport, token, owner, repository, 'smoke') != smoke
            or fetch(f"issues/{pin['issue']}") != issue
            or fetch(f"pulls/{pin['promotion_pr']}") != promotion
            or _merged_sources(fetch, {pin['issue']: (start, end)}, repository_id, resolve) != sources
            or final_events != events):
        raise ValueError('Historical observation changed during verification')
    return {'changes': [f"issue-{pin['issue']}"], 'commits': [pin['source']]}
