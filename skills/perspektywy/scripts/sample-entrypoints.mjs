import { hostTool } from '../../github-flow/scripts/host-tools.mjs';
import { execFileSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { posix } from 'node:path';
import { parseArgs } from 'node:util';

const sourceExtension = /\.(?:[cm]?[jt]sx?|py|go|rs|java|kt|cs|rb|php|swift|cpp|cc|c|h|hpp)$/i;
const excludedDirectory = /(?:^|\/)(?:__tests__|__mocks__|tests?|fixtures?|vendor|node_modules|generated|dist|build)(?:\/|$)/i;
const excludedFile = /(?:[._-](?:test|spec|generated|min)\.|\.d\.ts$)/i;
const historySampleSize = 12;

// Keep seeded draws independent of the host locale and ICU version.
function comparePaths(left, right) {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

function moduleOf(path) {
  const parent = posix.dirname(path);
  return parent.split('/').slice(0, 2).join('/');
}

function choose(items, seed, label) {
  if (items.length === 0) return undefined;
  const digest = createHash('sha256').update(JSON.stringify([seed, label])).digest();
  return items[digest.readUInt32BE(0) % items.length];
}

function run() {
  const { values } = parseArgs({
    options: {
      repo: { type: 'string' },
      base: { type: 'string' },
      head: { type: 'string' },
      scope: { type: 'string', default: '.' },
      seed: { type: 'string' },
    },
  });
  const { repo, base, head, scope, seed = randomBytes(8).toString('hex') } = values;
  if (!repo || !base || !head || !seed || seed.length > 128 ||
      (scope !== '.' && (posix.isAbsolute(scope) || /[\\:]/.test(scope) ||
       scope.split('/').some(part => !part || part === '.' || part === '..')))) {
    throw new Error('Use --repo, --base and --head, with optional --scope <relative-directory> and --seed.');
  }

  const gitFile = hostTool('git');
  const git = (...args) => execFileSync(
    gitFile, ['--literal-pathspecs', '-C', repo, ...args],
    { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024, timeout: 15_000, stdio: ['ignore', 'pipe', 'pipe'] },
  );
  const resolveCommit = ref => git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').trim();
  const baseSha = resolveCommit(base);
  const headSha = resolveCommit(head);
  const inScope = path => scope === '.' || path.startsWith(scope + '/');
  const source = path => inScope(path) && sourceExtension.test(path) &&
    !excludedDirectory.test(path) && !excludedFile.test(posix.basename(path));
  const splitPaths = value => value.split('\0').filter(Boolean);

  const changed = new Set(splitPaths(git('diff', '--name-only', '--no-renames',
    '--no-ext-diff', '-z', baseSha, headSha, '--')));
  const changedModules = new Set([...changed].filter(source).map(moduleOf));
  const files = splitPaths(git('ls-tree', '-r', '-z', headSha)).flatMap(entry => {
    const split = entry.indexOf('\t');
    const header = entry.slice(0, split);
    const path = entry.slice(split + 1);
    // Regular tracked files only. Skip symlinks and submodules.
    return /^100[0-7]{3} blob /.test(header) && source(path) && !changed.has(path) ? [path] : [];
  }).sort(comparePaths);

  const near = choose(files.filter(path => changedModules.has(moduleOf(path))), seed, 'near');
  const elsewhere = files.filter(path => !changedModules.has(moduleOf(path)));
  const otherModule = choose([...new Set(elsewhere.map(moduleOf))].sort(comparePaths), seed, 'other-module');
  const other = choose(elsewhere.filter(path => moduleOf(path) === otherModule), seed, 'other-file');

  const sample = files.filter(path => path !== near && path !== other);
  const datedSample = [];
  while (sample.length > 0 && datedSample.length < historySampleSize) {
    const path = choose(sample, seed, 'history-' + datedSample.length);
    sample.splice(sample.indexOf(path), 1);
    const lastChanged = git('log', '-1', '--format=%ct', headSha, '--', path).trim();
    if (!/^\d+$/.test(lastChanged)) throw new Error('No commit date for tracked file ' + path);
    datedSample.push({ path, time: Number(lastChanged) });
  }
  datedSample.sort((left, right) => left.time - right.time);

  const entrypoints = [];
  if (near) entrypoints.push({ kind: 'near', path: near });
  if (other) entrypoints.push({ kind: 'other', path: other });
  if (datedSample.length > 0) {
    const oldest = datedSample[0];
    entrypoints.push({ kind: 'older-sample', path: oldest.path,
      lastChanged: new Date(oldest.time * 1000).toISOString(), sampleSize: datedSample.length });
  }

  process.stdout.write(JSON.stringify({
    base: baseSha, head: headSha, scope, seed, eligibleFiles: files.length, entrypoints,
  }, null, 2) + '\n');
}

try {
  run();
} catch (error) {
  process.stderr.write((error.stderr || error.message).trim() + '\n');
  process.exitCode = 1;
}
