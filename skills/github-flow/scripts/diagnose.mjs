import { hostTool } from './host-tools.mjs';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import {profileAt, compareVersion, fullSha} from './deployment-profile.mjs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const expectedStates = ['decision-gate', 'needs-design', 'audit', 'spike', 'agent-ready', 'review', 'smoke', 'done'];
const run = (cmd, args, cwd) => {
  let file;
  try { file = hostTool(cmd); }
  catch { return { ok: false, code: 'tool-unavailable' }; }
  const result = spawnSync(file, args, { cwd, encoding: 'utf8', timeout: 20000, maxBuffer: 2 * 1024 * 1024, windowsHide: true, env: { ...process.env, GIT_OPTIONAL_LOCKS: '0', GH_NO_UPDATE_NOTIFIER: '1', GH_PROMPT_DISABLED: '1' } });
  if (result.error || result.status !== 0) return { ok: false, code: result.error?.code === 'ETIMEDOUT' ? 'timeout' : result.error?.code === 'ENOENT' ? 'tool-unavailable' : 'read-failed' };
  return { ok: true, text: result.stdout.trim() };
};
const json = (result) => {
  if (!result.ok) return result;
  try { return { ok: true, data: JSON.parse(result.text) }; }
  catch { return { ok: false, code: 'invalid-response' }; }
};
const isDir = (p) => { try { return statSync(p).isDirectory(); } catch { return false; } };
const pathState = (p) => { try { return { status: 'present', stat: statSync(p) }; } catch (e) { return { status: e.code === 'ENOENT' ? 'missing' : 'unverified' }; } };
const check = (id, state, evidence, next) => ({ id, state, evidence, next });

function remotePath(input) {
  const scp = /^git@github\.com:/i;
  if (scp.test(input)) return input.replace(scp, '');
  // Validate the raw path before URL can collapse dot segments.
  const match = /^(?:https|ssh):\/\/([^/]+)\/(.+)$/i.exec(input);
  if (!match || /[\\?#\s]/.test(input)) return null;
  try {
    const url = new URL(input);
    return url.hostname.toLowerCase() === 'github.com' ? match[2] : null;
  } catch { return null; }
}

function validSegment(value) {
  return /^[A-Za-z0-9_.-]+$/.test(value) && value !== '.' && value !== '..';
}

export function parseGitHubRemote(value) {
  const raw = remotePath(value.trim());
  if (!raw) return null;
  const parts = raw.replace(/\/$/, '').split('/');
  if (parts.length !== 2) return null;
  const owner = parts[0];
  const repo = parts[1].replace(/\.git$/i, '');
  return validSegment(owner) && validSegment(repo) ? { owner, repo } : null;
}

export function parseProjectArgument(value) {
  const match = /^(user|organization):([A-Za-z0-9-]+)\/([1-9][0-9]*)$/.exec(value);
  if (!match) return null;
  const number = Number(match[3]);
  if (!Number.isSafeInteger(number)) return null;
  return { projectOwnerType: match[1], projectOwnerLogin: match[2], projectNumber: number, statusFieldName: 'Status' };
}

export function assessProject(project, fieldName) {
  if (!project || !Array.isArray(project.fields?.nodes) || !Array.isArray(project.workflows?.nodes)) return { valid: false, code: 'incomplete-project' };
  const fields = project.fields.nodes.filter((f) => f?.name === fieldName);
  if (fields.length === 0) return { valid: false, code: 'configured-single-select-absent' };
  if (fields.length !== 1 || !Array.isArray(fields[0].options)) return { valid: false, code: 'ambiguous-field' };
  const names = fields[0].options.map((o) => o.name);
  const enabled = project.workflows.nodes.filter((w) => w.enabled === true).map((w) => w.name);
  const linked = project.workflows.nodes.filter((w) => w.name === 'Pull request linked to issue');
  return { valid: true, names, enabled, missing: expectedStates.filter((s) => !names.includes(s)), linkedState: linked.length === 1 && typeof linked[0].enabled === 'boolean' ? linked[0].enabled : null };
}

export function classifyProjectRead(response, project, fieldName) {
  if (!response?.ok || response.data?.errors?.length || !project || project.fields?.pageInfo?.hasNextPage !== false || project.workflows?.pageInfo?.hasNextPage !== false) return { state: 'unverified', code: 'incomplete-project-read' };
  const assessment = assessProject(project, fieldName);
  if (!assessment.valid) return { state: assessment.code === 'configured-single-select-absent' ? 'conflict' : 'unverified', code: assessment.code };
  return { state: 'ok', assessment };
}

function localGuidance(root, requested) {
  const found = [];
  let unreadable = false;
  const inspect = (p) => {
    const state = pathState(p);
    if (state.status === 'unverified') unreadable = true;
    if (state.status === 'present' && state.stat.isFile()) found.push(path.relative(root, p));
  };
  let current = requested;
  while (true) {
    for (const name of ['AGENTS.md', 'CLAUDE.md', 'docs.md']) {
      inspect(path.join(current, name));
    }
    if (current === root) break;
    const parent = path.dirname(current);
    if (parent === current || !path.relative(root, parent).split(path.sep).every((x) => x !== '..')) break;
    current = parent;
  }
  for (const p of ['.github/copilot-instructions.md', '.agents/skills/development-workflow/SKILL.md', '.agents/skills/work-orchestration/SKILL.md', '.agents/roles/README.md']) inspect(path.join(root, p));
  return { found: [...new Set(found)], unreadable };
}

function readWorkflowFiles(root) {
  const workflowDir = path.join(root, '.github', 'workflows');
  try {
    const dir = pathState(workflowDir);
    if (dir.status === 'missing') return [];
    if (!dir.stat?.isDirectory()) return null;
    return readdirSync(workflowDir).filter((n) => /\.ya?ml$/i.test(n)).sort();
  } catch { return null; }
}

function readConfig(root) {
  const configPath = path.join(root, '.github', 'workflow', 'project.json');
  const configState = pathState(configPath);
  if (configState.status !== 'present') return configState;
  try { return { status: 'present', data: JSON.parse(readFileSync(configPath, 'utf8')) }; }
  catch { return { status: 'invalid' }; }
}

function validConfig(c) {
  return ['user', 'organization'].includes(c?.projectOwnerType)
    && /^[A-Za-z0-9-]+$/.test(c.projectOwnerLogin || '')
    && Number.isSafeInteger(c.projectNumber) && c.projectNumber > 0
    && typeof c.statusFieldName === 'string' && Boolean(c.statusFieldName);
}

function resolveProject({ inventory, add }, configState, explicitProject) {
  const c = configState.data;
  let projectConfig = null;
  if (configState.status === 'missing') add('local-project-source', 'missing', 'Supported local Project config not found; GitHub Project existence is unknown.', 'Discover any other project configuration and live Project.');
  else if (configState.status === 'unverified') add('local-project-source', 'unverified', 'Project config could not be inspected.', 'Check file access without overwriting it.');
  else if (validConfig(c)) {
    projectConfig = c;
    inventory.projectSource = { file: '.github/workflow/project.json', ownerType: c.projectOwnerType, owner: c.projectOwnerLogin, number: c.projectNumber, statusField: c.statusFieldName };
    add('local-project-source', 'ok', 'Supported Project identity found in an existing config; live state is not implied.', 'Use this source rather than duplicating its identity.');
  } else {
    add('local-project-source', 'unverified', 'Project config is unreadable, malformed, or uses an unsupported schema.', 'Inspect the file without overwriting it.');
  }
  if (explicitProject) {
    const same = projectConfig && projectConfig.projectOwnerType === explicitProject.projectOwnerType
      && projectConfig.projectOwnerLogin.toLowerCase() === explicitProject.projectOwnerLogin.toLowerCase()
      && projectConfig.projectNumber === explicitProject.projectNumber;
    if (projectConfig && !same) {
      add('explicit-project', 'conflict', 'The supplied Project differs from the existing local Project config.', 'Resolve the canonical Project before a live Project read.');
      projectConfig = null;
    } else if (!projectConfig && configState.status !== 'missing') {
      add('explicit-project', 'unverified', 'The existing local Project config could not be reconciled with the supplied identity.', 'Inspect the existing config first.');
    } else if (!projectConfig) {
      projectConfig = explicitProject;
      inventory.projectSource = { source: 'explicit', ownerType: explicitProject.projectOwnerType, owner: explicitProject.projectOwnerLogin, number: explicitProject.projectNumber, statusField: explicitProject.statusFieldName };
      add('explicit-project', 'ok', 'A Project identity was supplied for a read; repository membership and controller enrollment are not verified.', 'Confirm the selected Project belongs to this repository.');
    } else add('explicit-project', 'ok', 'The supplied Project matches the local identity.', 'Use the configured status field.');
  }
  return projectConfig;
}

function readRemotes(root, execute) {
  const remotes = execute('git', ['remote'], root);
  const names = remotes.ok && remotes.text ? remotes.text.split(/\r?\n/).filter(Boolean) : [];
  const value = names.length === 1 ? execute('git', ['remote', 'get-url', names[0]], root) : null;
  return { remotes, names, value };
}

function reportRemote({ inventory, add }, { remotes, names, value }) {
  inventory.remoteNames = names;
  let identity = null;
  if (!remotes.ok) add('remote-identity', 'unverified', `Cannot list Git remotes: ${remotes.code}.`, 'Check local Git access.');
  else if (names.length === 0) add('remote-identity', 'missing', 'No Git remotes configured locally.', 'Choose a repository destination if appropriate.');
  else if (names.length !== 1) add('remote-identity', 'unverified', 'Multiple remotes; no repository selected automatically.', 'Determine the intended remote.');
  else {
    identity = value.ok ? parseGitHubRemote(value.text) : null;
    if (identity) { inventory.githubRepository = identity; add('remote-identity', 'ok', 'One GitHub remote identified; credentials are not printed.', 'Confirm it is the intended delivery repository.'); }
    else add('remote-identity', 'unverified', 'Remote is unreadable, unsupported, or not github.com.', 'Determine the provider and repository identity.');
  }
  return identity;
}

function updateVersions(runtime, refs, remoteHeads) {
  const heads = new Map();
  if (remoteHeads.ok) {
    for (const line of remoteHeads.text.split(/\r?\n/)) {
      const [sha, ref] = line.split('\t');
      if (fullSha.test(sha) && refs.includes(ref)) heads.set(ref, sha);
    }
  }
  for (const [target, evidence] of Object.entries(runtime)) {
    evidence.expected = heads.get('refs/heads/' + target) ?? null;
    evidence.state = compareVersion(evidence.expected, evidence.observed);
  }
}

function readProject(root, projectConfig, execute) {
  const rootField = projectConfig.projectOwnerType === 'user' ? 'user' : 'organization';
  const query = `query($login:String!,$number:Int!){ ${rootField}(login:$login){ projectV2(number:$number){ fields(first:100){ nodes{ ... on ProjectV2SingleSelectField { name options { name } } } pageInfo{hasNextPage} } workflows(first:100){ nodes{ name enabled } pageInfo{hasNextPage} } } } }`;
  const project = json(execute('gh', ['api', 'graphql', '-f', `query=${query}`, '-f', `login=${projectConfig.projectOwnerLogin}`, '-F', `number=${projectConfig.projectNumber}`], root));
  const board = project.ok ? project.data?.data?.[rootField]?.projectV2 : null;
  return { response: project, board };
}

function reportProject({ inventory, add }, { response, board }, projectConfig) {
  const verdict = classifyProjectRead(response, board, projectConfig.statusFieldName);
  if (verdict.state !== 'ok') {
    const evidence = verdict.state === 'conflict' ? 'The configured Status field is absent or is not a single-select field in the completely read Project.' : 'Project fields or complete workflows are unavailable or ambiguous.';
    add('github-project', verdict.state, evidence, 'Compare the authoritative local config with the Project; do not change either automatically.');
    return;
  }
  const assessment = verdict.assessment;
  inventory.liveProject = { statusOptions: assessment.names, enabledWorkflows: assessment.enabled };
  add('github-project', 'ok', 'Configured Project status options and enabled workflow names read; filters and targets not checked.', 'Inspect workflow details and local state mapping.');
  add('target-status-names', assessment.missing.length ? 'unverified' : 'ok', assessment.missing.length ? `Target names not all present: ${assessment.missing.join(', ')}. A local mapping may exist.` : 'All target status names are present; semantics not proved.', 'Verify mappings and meaning before proposing changes.');
  const linkEvidence = assessment.linkedState === true ? 'Native PR-linked-to-issue workflow is enabled; its target and possible competing owner require inspection.' : assessment.linkedState === false ? 'Native PR-linked-to-issue workflow is disabled.' : 'Native PR-linked-to-issue workflow was not uniquely identified.';
  add('native-link-workflow', assessment.linkedState === false ? 'ok' : 'unverified', linkEvidence, 'Check target, triggers, and transition ownership.');
}

function readLive(root, identity, projectConfig, execute) {
  const api = `repos/${identity.owner}/${identity.repo}`;
  const repository = json(execute('gh', ['api', api], root));
  if (!repository.ok || !repository.data?.default_branch) return { repository };
  const files = json(execute('gh', ['api', `${api}/contents/.github/workflows?ref=${encodeURIComponent(repository.data.default_branch)}`], root));
  const board = projectConfig ? readProject(root, projectConfig, execute) : null;
  return { repository, files, board };
}

function reportLive(ctx, { repository, files, board }, projectConfig) {
  const { inventory, add } = ctx;
  if (!repository.ok || !repository.data?.default_branch) { add('github-live', 'unverified', `Repository metadata unavailable: ${repository.code || 'incomplete-response'}.`, 'Check network and GitHub access.'); return; }
  inventory.liveRepository = { defaultBranch: repository.data.default_branch, private: repository.data.private, issuesEnabled: repository.data.has_issues };
  add('github-live', 'ok', 'Repository metadata read from GitHub; other settings require independent checks.', 'Compare with local instructions.');
  if (files.ok && Array.isArray(files.data)) {
    inventory.defaultBranchWorkflowFiles = files.data.filter((f) => f.type === 'file' && /\.ya?ml$/i.test(f.name)).map((f) => f.name).sort();
    add('default-branch-workflows', 'ok', 'Workflow filenames read from the default branch; active status and semantics not verified.', 'Inspect Actions, permissions, and owners.');
  } else add('default-branch-workflows', 'unverified', `Workflow listing unavailable: ${files.code || 'unexpected-response'}.`, 'Check access; do not assume the directory is missing.');
  if (!projectConfig) { add('github-project', 'unverified', 'No unambiguous Project identity; GitHub Project was not searched.', 'Identify the canonical Project without assuming it is absent.'); return; }
  reportProject(ctx, board, projectConfig);
}

function reportLocal({ inventory, add }, guidance, files) {
  inventory.guidance = guidance.found;
  const next = 'Read applicable guidance; propose local instructions if needed.';
  if (guidance.unreadable) {
    add('local-guidance', 'unverified', 'Some instruction locations could not be inspected; inventory may be incomplete.', next);
  } else if (guidance.found.length) {
    add('local-guidance', 'ok', 'Instruction files found; contents and applicability require review.', next);
  } else {
    add('local-guidance', 'missing', 'No supported instruction file found along the requested path.', next);
  }
  inventory.localWorkflowFiles = files;
  const inspect = 'Inspect relevant workflows and their owners.';
  if (files === null) {
    add('local-workflow-files', 'unverified', 'Local workflow directory could not be read.', inspect);
  } else {
    add('local-workflow-files', files.length ? 'ok' : 'missing',
      `${files.length} local workflow files observed; deployment and behavior not verified.`, inspect);
  }
}

export function diagnose(requestedPath, live = false, explicitProject = null, observed = {}, execute = run) {
  const requested = path.resolve(requestedPath);
  const report = { schemaVersion: 1, observedAt: new Date().toISOString(), scope: { requestedPath: requested, liveRequested: live }, checks: [], inventory: {}, limitations: [
    'Local presence does not prove a rule is current or deployed.',
    'Project workflow triggers, filters, target fields, and all concurrent owners are not verified by this helper.',
    'Issue/PR readiness, actual review, checks, smoke, permissions, secret values, and full board health are not evaluated.'
  ] };
  const add = (id, state, evidence, next) => report.checks.push(check(id, state, evidence, next));
  if (!isDir(requested)) { add('repository', 'unverified', 'Requested path is not an accessible directory.', 'Select an existing directory.'); return report; }
  const rootRead = execute('git', ['rev-parse', '--show-toplevel'], requested);
  if (!rootRead.ok) { add('repository', 'unverified', `Git root unavailable: ${rootRead.code}.`, 'Check Git access or initialize a repository if appropriate.'); return report; }
  const root = path.resolve(rootRead.text); report.scope.repositoryRoot = root;
  const profile = profileAt(root);
  report.inventory.deploymentProfile = profile;
  add('deployment-profile', profile.state, 'Project-owned declaration in agf-deployment.json.', 'Read start and verify for each target; collect a fresh runtime observation.');
  if (profile.state === 'ok') {
    profile.runtime = {};
    for (const target of ['smoke', 'main']) {
      profile.runtime[target] = {expected: null, observed: observed[target] ?? null, state: compareVersion(null, observed[target])};
    }
  }
  if (path.relative(root, requested).split(path.sep).includes('..')) { add('repository', 'unverified', 'Requested directory is outside the resolved repository.', 'Choose an unambiguous repository path.'); return report; }
  add('repository', 'ok', 'Git root resolved locally.', 'Read the applicable repository instructions.');
  const ctx = { inventory: report.inventory, add };
  reportLocal(ctx, localGuidance(root, requested), readWorkflowFiles(root));
  const projectConfig = resolveProject(ctx, readConfig(root), explicitProject);
  const remote = readRemotes(root, execute);
  const identity = reportRemote(ctx, remote);
  if (!live) { add('github-live', 'unverified', 'Live GitHub reads were not requested.', 'Use --live when appropriate and allowed.'); return report; }
  if (!identity) { add('github-live', 'unverified', 'A unique GitHub remote is required for live reads.', 'Resolve repository identity before retrying.'); return report; }
  if (profile.runtime) {
    const refs = Object.keys(profile.runtime).map(target => 'refs/heads/' + target);
    updateVersions(profile.runtime, refs, execute('git', ['ls-remote', '--heads', '--', remote.names[0], ...refs], root));
  }
  reportLive(ctx, readLive(root, identity, projectConfig, execute), projectConfig);
  return report;
}

function main(args) {
  let repo = process.cwd(), live = false, project = null;
  const observed = {};
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--live') live = true;
    else if (['--observed-smoke', '--observed-main'].includes(args[i])) {
      const target = args[i].slice('--observed-'.length);
      const value = args[++i];
      if (observed[target] || !(value === 'stopped' || fullSha.test(value ?? ''))) {
        process.stderr.write('Supply one full runtime SHA or stopped for each observed target.\n'); process.exitCode = 2; return;
      }
      observed[target] = value;
    }
    else if (args[i] === '--repo' && args[i + 1] && !args[i + 1].startsWith('--')) repo = args[++i];
    else if (args[i] === '--project' && args[i + 1] && !project) {
      project = parseProjectArgument(args[++i]);
      if (!project) { process.stderr.write('Invalid Project identity; expected user:OWNER/NUMBER or organization:OWNER/NUMBER.\n'); process.exitCode = 2; return; }
    }
    else { process.stderr.write('Usage: node diagnose.mjs [--repo <path>] [--live] [--project user:OWNER/NUMBER|organization:OWNER/NUMBER]\n'); process.exitCode = 2; return; }
  }
  process.stdout.write(JSON.stringify(diagnose(repo, live, project, observed), null, 2) + '\n');
}
if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url))) main(process.argv.slice(2));
