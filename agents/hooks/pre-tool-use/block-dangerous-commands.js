#!/usr/bin/env node
/**
 * Block Dangerous Commands - PreToolUse Hook for Bash
 * Blocks dangerous patterns before execution. Logs to: ~/.claude/hooks-logs/
 *
 * Accident guard for git and shell habits, not a security boundary: the nono sandbox enforces the filesystem limits.
 * Each rule matches one simple command (heredocs, quoted strings and shell separators are handled by lib/shell.js).
 *
 * SAFETY_LEVEL: 'critical' | 'high' | 'strict'
 *   critical - rm of the home directory or the current directory contents
 *   high     - + piping URLs to a shell, the user's git rules (clean, reset --hard, discarding the tree, add -A,
 *              --no-verify, force push to main)
 *   strict   - + any force push, sudo rm, docker prune
 *
 * Setup in .claude/settings.json:
 * {
 *   "hooks": {
 *     "PreToolUse": [{
 *       "matcher": "Bash",
 *       "hooks": [{ "type": "command", "command": "node /path/to/block-dangerous-commands.js" }]
 *     }]
 *   }
 * }
 */

const fs = require('fs');
const path = require('path');
const { commands, git } = require('../lib/shell.js');

const SAFETY_LEVEL = 'high';

const HOME_TARGET = /^(?:~|\$HOME|\$\{HOME\})(?:\/\*?)?$/;
const CWD_TARGET = /^(?:\.\/?|\*|\.\/\*)$/;
const ROOT_TARGET = /^\/(?:[^/]+\/?)?\*?$/;
const DEFAULT_BRANCH_REF = /^\+?(?:[^:]*:)?(?:refs\/heads\/)?(?:main|master)$/;
const isForceFlag = (a) => a === '--force' || a.startsWith('--force-with-lease') || /^-[a-zA-Z]*f[a-zA-Z]*$/.test(a);
const gitSub = (c, ...subs) => c[0] === 'git' && subs.includes(git(c).sub);

const PATTERNS = [
  { level: 'critical', id: 'rm-home', reason: 'rm targeting home directory',
    match: (c) => c[0] === 'rm' && c.slice(1).some((a) => HOME_TARGET.test(a)) },
  { level: 'critical', id: 'rm-cwd', reason: 'rm deleting current directory contents',
    match: (c) => c[0] === 'rm' && c.slice(1).some((a) => CWD_TARGET.test(a)) },
  { level: 'critical', id: 'rm-root', reason: 'rm targeting / or a top-level system directory',
    match: (c) => c[0] === 'rm' && c.slice(1).some((a) => ROOT_TARGET.test(a)) },

  { level: 'high', id: 'curl-pipe-sh', reason: 'piping URL to shell (RCE risk)',
    match: (c) => /^(?:ba|z)?sh$/.test(c[0]) && c.prev && /^(?:curl|wget)$/.test(c.prev[0]) },
  { level: 'high', id: 'git-force-main', reason: 'force push to main/master',
    match: (c) => {
      if (!gitSub(c, 'push')) return false;
      const args = git(c).args;
      return args.some((a) => isForceFlag(a) || a.startsWith('+')) && args.some((a) => DEFAULT_BRANCH_REF.test(a));
    } },
  { level: 'high', id: 'git-reset-hard', reason: 'git reset --hard loses uncommitted work',
    match: (c) => gitSub(c, 'reset') && git(c).args.includes('--hard') },
  { level: 'high', id: 'git-clean', reason: 'git clean deletes untracked files (never run it)',
    match: (c) => gitSub(c, 'clean') },
  { level: 'high', id: 'git-discard-tree', reason: 'discards changes in the whole tree',
    match: (c) => {
      if (!gitSub(c, 'checkout', 'restore')) return false;
      const { sub, args } = git(c);
      const stagedOnly = sub === 'restore' && args.includes('--staged') && !args.includes('--worktree');
      const branching = sub === 'checkout' && args.some((a) => /^(?:-[bB]|--orphan)$/.test(a));
      return !stagedOnly && !branching && args.some((a) => a === '.' || a === ':/');
    } },
  { level: 'high', id: 'git-no-verify', reason: 'skipping git hooks (fix the hook failure instead)',
    match: (c) => {
      if (!gitSub(c, 'commit', 'push')) return false;
      const { sub, args } = git(c);
      // In a short-flag cluster, everything after a flag that takes a value is that value: -uno is -u no.
      return args
        .filter((a, i) => !/^(?:-m|-F|-C|-c|--message|--file)$/.test(args[i - 1]))
        .some((a) => a === '--no-verify' || (sub === 'commit' && /^-[a-zA-Z]+$/.test(a) && /^[^mFCctuS]*n/.test(a.slice(1))));
    } },
  { level: 'high', id: 'git-add-all', reason: 'git add -A/. stages files you did not touch (stage by path)',
    match: (c) => {
      if (!gitSub(c, 'add')) return false;
      const args = git(c).args;
      const paths = args.filter((a) => !a.startsWith('-'));
      return paths.includes('.') || (args.some((a) => a === '-A' || a === '--all') && !paths.length);
    } },
  { level: 'high', id: 'chmod-777', reason: 'chmod 777 is a security risk',
    match: (c) => c[0] === 'chmod' && c.includes('777') },
  { level: 'high', id: 'docker-vol-rm', reason: 'docker volume deletion loses data',
    match: (c) => c[0] === 'docker' && c[1] === 'volume' && ['rm', 'prune'].includes(c[2]) },

  { level: 'strict', id: 'git-force-any', reason: 'force push (use --force-with-lease)',
    match: (c) => gitSub(c, 'push') && git(c).args.some((a) => isForceFlag(a) && !a.startsWith('--force-with-lease')) },
  { level: 'strict', id: 'sudo-rm', reason: 'sudo rm has elevated privileges',
    match: (c) => c.sudo && c[0] === 'rm' },
  { level: 'strict', id: 'docker-prune', reason: 'docker prune removes images',
    match: (c) => c[0] === 'docker' && ['system', 'image'].includes(c[1]) && c[2] === 'prune' },
  { level: 'strict', id: 'crontab-r', reason: 'removes all cron jobs',
    match: (c) => c[0] === 'crontab' && c.includes('-r') },
];

const LEVELS = { critical: 1, high: 2, strict: 3 };
const EMOJIS = { critical: '\u{1F6A8}', high: '\u26D4', strict: '\u26A0\uFE0F' };
const LOG_DIR = path.join(process.env.HOME, '.claude', 'hooks-logs');

function log(data) {
  try {
    if (!fs.existsSync(LOG_DIR)) fs.mkdirSync(LOG_DIR, { recursive: true });
    const file = path.join(LOG_DIR, `${new Date().toISOString().slice(0, 10)}.jsonl`);
    fs.appendFileSync(file, JSON.stringify({ ts: new Date().toISOString(), ...data }) + '\n');
  } catch {}
}

function checkCommand(cmd, safetyLevel = SAFETY_LEVEL) {
  const threshold = LEVELS[safetyLevel] || 2;
  for (const c of commands(cmd)) {
    for (const p of PATTERNS) {
      if (LEVELS[p.level] <= threshold && p.match(c)) {
        return { blocked: true, pattern: p };
      }
    }
  }
  return { blocked: false, pattern: null };
}

async function main() {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;

  try {
    const data = JSON.parse(input);
    const { tool_name, tool_input, session_id, cwd, permission_mode } = data;
    if (tool_name !== 'Bash') return console.log('{}');

    const cmd = tool_input?.command || '';
    const result = checkCommand(cmd);

    if (result.blocked) {
      const p = result.pattern;
      log({ level: 'BLOCKED', id: p.id, priority: p.level, cmd, session_id, cwd, permission_mode });
      return console.log(JSON.stringify({
        hookSpecificOutput: {
          hookEventName: 'PreToolUse',
          permissionDecision: 'deny',
          permissionDecisionReason: `${EMOJIS[p.level]} [${p.id}] ${p.reason}`
        }
      }));
    }
    console.log('{}');
  } catch (e) {
    log({ level: 'ERROR', error: e.message });
    console.log('{}');
  }
}

if (require.main === module) {
  main();
} else {
  module.exports = { PATTERNS, LEVELS, SAFETY_LEVEL, checkCommand };
}
