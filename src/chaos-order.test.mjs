import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { hostTool } from '../skills/github-flow/scripts/host-tools.mjs';

const script = fileURLToPath(new URL('../skills/perspektywy/scripts/sample-entrypoints.mjs', import.meta.url));

test('Chaos selects the same paths across locales in UTF-16 order', t => {
  const scratch = resolve('.tmp');
  mkdirSync(scratch, { recursive: true });
  const repo = mkdtempSync(join(scratch, 'chaos-'));
  t.after(() => rmSync(repo, { recursive: true, force: true }));
  const git = (...args) => execFileSync(hostTool('git'), args, { cwd: repo, encoding: 'utf8' });
  const put = (path, text) => {
    const file = join(repo, path);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, text);
  };
  const commit = message => {
    git('add', '.');
    git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
      'commit', '--no-gpg-sign', '-qm', message);
  };
  git('init', '-q');
  for (const name of ['Łódź', 'alpha', 'Zulu', 'Äpfel']) {
    put('src/local/' + name + '.js', 'base');
    put('lib/' + name + '/item.js', 'base');
  }
  put('src/local/change.js', 'before');
  commit('base');
  put('src/local/change.js', 'after');
  commit('head');

  const sample = locale => JSON.parse(execFileSync(process.execPath, [
    script, '--repo', repo, '--base', 'HEAD^', '--head', 'HEAD', '--seed', 'agf457',
  ], { encoding: 'utf8', env: { ...process.env, LANG: locale, LC_ALL: locale } }));
  const first = sample('de_DE.UTF-8');
  assert.deepEqual(sample('sv_SE.UTF-8'), first);
  // Both draws select index 2 from Zulu, alpha, Äpfel, Łódź.
  assert.deepEqual(first.entrypoints.slice(0, 2), [
    { kind: 'near', path: 'src/local/Äpfel.js' },
    { kind: 'other', path: 'lib/Äpfel/item.js' },
  ]);
});
