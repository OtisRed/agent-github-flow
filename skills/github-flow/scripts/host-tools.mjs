import { accessSync, constants, statSync } from 'node:fs';

// Only system installations. Never search the caller's repository or PATH.
const locations = {
  win32: {
    git: ['C:/Program Files/Git/cmd/git.exe', 'C:/Program Files/Git/bin/git.exe'],
    gh: ['C:/Program Files/GitHub CLI/gh.exe'],
  },
  linux: {
    git: ['/usr/bin/git', '/usr/local/bin/git'],
    gh: ['/usr/bin/gh', '/usr/local/bin/gh'],
  },
};

function executable(file) {
  try {
    accessSync(file, constants.X_OK);
    return statSync(file).isFile();
  } catch { return false; }
}

export function hostTool(name, platform = process.platform, available = executable) {
  if (name !== 'git' && name !== 'gh') throw new TypeError('Unsupported tool');
  const candidates = locations[platform]?.[name] ?? [];
  const file = candidates.find(available);
  if (file) return file;
  const error = new Error('tool-unavailable: ' + name + ' (' + platform + ')');
  error.code = 'ENOENT';
  throw error;
}
