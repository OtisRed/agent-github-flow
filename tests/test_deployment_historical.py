"""Historical recovery accepts only an explicit, independently checked identity."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from deployment_historical import historical_scope, validate_historical_pin
from deployment_source import promoted_scope


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.pin = {'main': 'a'*40, 'base': 'b'*40, 'candidate': 'c'*40, 'tree': 'd'*40,
                    'source': 'e'*40, 'issue': 1, 'cycle': 2, 'source_pr': 3, 'promotion_pr': 4}
        self.p = copy.deepcopy(self.pin)
        self.file = {'filename': 'AGENTS.md', 'status': 'modified', 'sha': 'f'*40}
        self.issue = {'number': 1, 'state': 'closed', 'state_reason': 'completed',
                      'created_at': '2026-01-01T00:00:00Z', 'closed_at': '2026-01-03T00:00:00Z'}
        self.events = [{'id': 2, 'event': 'closed', 'created_at': '2026-01-03T00:00:00Z'}]
        self.source = {'number': 3, 'body': 'Refs #1', 'state': 'closed',
                       'merged_at': '2026-01-02T00:00:00Z', 'merge_commit_sha': 'e'*40,
                       'base': {'ref': 'smoke', 'repo': {'id': 20}}}
        self.promotion = {'number': 4, 'merged': True, 'merged_at': '2026-01-04T00:00:00Z',
                          'base': {'ref': 'main', 'sha': 'b'*40, 'repo': {'id': 20}},
                          'head': {'sha': 'c'*40, 'repo': {'id': 20}}}
        self.main = {'sha': 'a'*40, 'parents': [{'sha': 'b'*40}, {'sha': 'c'*40}], 'tree': {'sha': 'd'*40}}
        self.candidate = {'sha': 'c'*40, 'parents': [{'sha': 'b'*40}], 'tree': {'sha': 'd'*40}}
        self.current = 'a'*40
        self.candidate_files = [copy.deepcopy(self.file)]

    def transport(self, path, token, *, body=None):
        if path == '/graphql':
            self.assertEqual(body['variables']['number'], 4)
            return {'data': {'repository': {'pullRequest': {'number': 4, 'merged': True,
                                                               'mergeCommit': {'oid': 'a'*40}}}}}, None
        if path == '/repos/example/repo': return {'id': 20}, None
        suffix = path.removeprefix('/repos/example/repo/')
        if suffix == 'branches/main': return {'commit': {'sha': self.current}}, None
        if suffix == 'branches/smoke': return {'commit': {'sha': '9'*40}}, None
        if suffix == 'issues/1': return self.issue, None
        if suffix.startswith('issues/1/events?'): return self.events, None
        if suffix.startswith('pulls?'): return [self.source], None
        if suffix == 'pulls/4': return self.promotion, None
        if suffix == 'commits/' + 'a'*40: return self.main, None
        if suffix == 'git/commits/' + 'a'*40: return self.main, None
        if suffix == 'git/commits/' + 'c'*40: return self.candidate, None
        if suffix.startswith('pulls/3/files?'): return [self.file], None
        if suffix.startswith('compare/' + 'e'*40): return {'merge_base_commit': {'sha': 'e'*40}}, None
        if suffix.startswith('compare/'): return {'status': 'ahead', 'files': self.candidate_files}, None
        raise AssertionError(path)

    def scope(self):
        return historical_scope(self.transport, 'token', 'example', 'repo', 20, 'a'*40, self.p)

    def test_exact_history_and_source_returns_only_authorized_issue(self):
        self.assertEqual(self.scope(), {'changes': ['issue-1'], 'commits': ['e'*40]})

    def test_changed_evidence_is_blocked(self):
        mutations = [
            lambda t: t.p.update(main='0'*40),
            lambda t: t.p.update(cycle=8),
            lambda t: t.issue.update(state='open'),
            lambda t: t.source.update(merge_commit_sha='0'*40),
            lambda t: t.promotion['head'].update(sha='0'*40),
            lambda t: t.main.update(parents=[{'sha': 'b'*40}]),
            lambda t: t.candidate['tree'].update(sha='0'*40),
            lambda t: t.candidate_files.append({'filename': 'other', 'status': 'added', 'sha': 'f'*40}),
            lambda t: t.candidate_files[0].update(sha='0'*40),
            lambda t: setattr(t, 'current', '0'*40),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.setUp(); mutate(self)
                with self.assertRaises((ValueError, KeyError)):
                    self.scope()

    def test_malformed_pins_are_rejected(self):
        for key in self.pin:
            with self.subTest(missing=key):
                p = dict(self.pin); del p[key]
                with self.assertRaises(ValueError): validate_historical_pin(p)
        with self.assertRaises(ValueError): validate_historical_pin({**self.pin, 'issue': True})

    def test_pin_is_not_used_for_other_commits_and_cannot_override_selective_mode(self):
        class NoReceipt:
            def promotion_receipt(self, *_): raise FileNotFoundError('missing')
        with self.assertRaises(FileNotFoundError):
            promoted_scope(self.transport, 'token', 'example', 'repo', 20, 'a'*40,
                           NoReceipt(), historical_pin={**self.pin, 'main': '0'*40})
        with self.assertRaises(ValueError):
            promoted_scope(self.transport, 'token', 'example', 'repo', 20, 'a'*40,
                           NoReceipt(), historical_pin=self.pin, selective_state_path='/unused')
        with self.assertRaises(ValueError):
            promoted_scope(self.transport, 'token', 'example', 'repo', 20, 'a'*40,
                           NoReceipt(), historical_pin='bad')

    def test_scope_is_independently_rechecked_during_attestation(self):
        from deployment_attestation import attest
        request = {'id': 'main-' + 'a'*40, 'repository_id': 20, 'target': 'main',
                   'commit': 'a'*40, 'changes': ['issue-1']}
        class Store:
            def get_attempt(self, _): return {'request': request, 'status': 'running'}
        project = {'repository_id': 20, 'deployment_enabled': True, 'owner': 'example',
                   'repository': 'repo', 'deployment_historical_pin': self.pin,
                   'deployment_checks': {'main': [{'context': 'verify', 'app_id': 7}]}}
        with patch('deployment_attestation.verify_head_and_ci', return_value=True):
            self.assertTrue(attest({'projects': [project]}, request, 'token', Store(), self.transport))
            self.candidate_files[0]['sha'] = '0'*40
            with self.assertRaises(ValueError):
                attest({'projects': [project]}, request, 'token', Store(), self.transport)


if __name__ == '__main__':
    unittest.main()
