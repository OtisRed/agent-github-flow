import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { hostTool } from '../scripts/host-tools.mjs';

test('system locations preserve spaces and use the first available executable', () => {
  const all = () => true;
  assert.equal(hostTool('git', 'win32', all), 'C:/Program Files/Git/cmd/git.exe');
  assert.equal(hostTool('gh', 'win32', all), 'C:/Program Files/GitHub CLI/gh.exe');
  assert.equal(hostTool('git', 'linux', all), '/usr/bin/git');
  assert.equal(hostTool('gh', 'linux', file => file.startsWith('/usr/local/')), '/usr/local/bin/gh');
});

test('missing binaries do not fall back to a bare command or another program', () => {
  for (const platform of ['linux', 'win32', 'unsupported']) {
    for (const name of ['git', 'gh']) {
      assert.throws(() => hostTool(name, platform, () => false), {
        code: 'ENOENT', message: 'tool-unavailable: ' + name + ' (' + platform + ')',
      });
    }
  }
  assert.throws(() => hostTool('../git'), TypeError);
});

test('real Git runs with no PATH and keeps the argument boundary', () => {
  const output = execFileSync(hostTool('git'), ['-c', 'agf.value=a b', 'config', '--get', 'agf.value'],
    { encoding: 'utf8', env: { ...process.env, PATH: '' }, timeout: 5000 });
  assert.equal(output.trim(), 'a b');
});
