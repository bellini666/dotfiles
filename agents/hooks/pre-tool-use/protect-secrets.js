#!/usr/bin/env node
/**
 * Protect Secrets - PreToolUse Hook for Read|Edit|Write|Bash
 * Accident guard, not a security boundary: it stops Claude from casually reading or copying secret files.
 * The nono sandbox is the boundary, so exfiltration and indirect readers (xargs, find -exec) are not covered.
 * Logs to: ~/.claude/hooks-logs/
 *
 * SAFETY_LEVEL: 'critical' | 'high' | 'strict'
 *   critical - SSH keys, AWS creds, .env files only
 *   high     - + secrets files, bare environment dumps
 *   strict   - + database configs, any config that might contain secrets
 *
 * Setup in .claude/settings.json:
 * {
 *   "hooks": {
 *     "PreToolUse": [{
 *       "matcher": "Read|Edit|Write|Bash",
 *       "hooks": [{ "type": "command", "command": "node /path/to/protect-secrets.js" }]
 *     }]
 *   }
 * }
 */

const fs = require('fs');
const path = require('path');
const { commands, git } = require('../lib/shell.js');

const SAFETY_LEVEL = 'high';

// Files explicitly safe to access (templates, examples)
const ALLOWLIST = [
  /\.env\.example$/i, /\.env\.sample$/i, /\.env\.template$/i,
  /\.env\.schema$/i, /\.env\.defaults$/i, /env\.example$/i, /example\.env$/i,
];

// Committed dev defaults and k8s manifests holding ARNs or SOPS values, never plaintext.
const NON_SECRET_PATH = /(?<![\w./{},*~-])[~.]?\/?(?:[\w-][\w.-]*\/)*config\/(?:k8s\/(?:[\w-][\w.-]*\/)*secrets\.ya?ml|local\/local\.env)(?=$|[\s"'|;&)])/g;
// Only reading these paths is safe. Copying or deleting them stays blocked.
const READ_VERBS = new Set(['cat', 'source']);

// Sensitive file patterns for Read, Edit, Write tools
const SENSITIVE_FILES = [
  // CRITICAL
  { level: 'critical', id: 'env-file',           regex: /(?:^|\/)\.env(?:\.[^/]*)?$/,                    reason: '.env file contains secrets' },
  { level: 'critical', id: 'envrc',              regex: /(?:^|\/)\.envrc$/,                              reason: '.envrc (direnv) contains secrets' },
  { level: 'critical', id: 'ssh-private-key',    regex: /(?:^|\/)\.ssh\/id_[^/]+$/,                      reason: 'SSH private key' },
  { level: 'critical', id: 'ssh-private-key-2',  regex: /(?:^|\/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)$/,  reason: 'SSH private key' },
  { level: 'critical', id: 'ssh-authorized',     regex: /(?:^|\/)\.ssh\/authorized_keys$/,               reason: 'SSH authorized_keys' },
  { level: 'critical', id: 'aws-credentials',    regex: /(?:^|\/)\.aws\/credentials$/,                   reason: 'AWS credentials file' },
  { level: 'critical', id: 'aws-config',         regex: /(?:^|\/)\.aws\/config$/,                        reason: 'AWS config may contain secrets' },
  { level: 'critical', id: 'kube-config',        regex: /(?:^|\/)\.kube\/config$/,                       reason: 'Kubernetes config contains credentials' },
  { level: 'critical', id: 'pem-key',            regex: /\.pem$/i,                                       reason: 'PEM key file' },
  { level: 'critical', id: 'key-file',           regex: /\.key$/i,                                       reason: 'Key file' },
  { level: 'critical', id: 'p12-key',            regex: /\.(p12|pfx)$/i,                                 reason: 'PKCS12 key file' },

  // HIGH
  { level: 'high', id: 'credentials-json',       regex: /(?:^|\/)credentials\.json$/i,                   reason: 'Credentials file' },
  { level: 'high', id: 'secrets-file',           regex: /(?:^|\/)(secrets?|credentials?)\.(json|ya?ml|toml)$/i, reason: 'Secrets configuration file' },
  { level: 'high', id: 'service-account',        regex: /service[_-]?account.*\.json$/i,                 reason: 'GCP service account key' },
  { level: 'high', id: 'gcloud-creds',           regex: /(?:^|\/)\.config\/gcloud\/.*(credentials|tokens)/i, reason: 'GCloud credentials' },
  { level: 'high', id: 'azure-creds',            regex: /(?:^|\/)\.azure\/(credentials|accessTokens)/i,  reason: 'Azure credentials' },
  { level: 'high', id: 'docker-config',          regex: /(?:^|\/)\.docker\/config\.json$/,               reason: 'Docker config may contain registry auth' },
  { level: 'high', id: 'netrc',                  regex: /(?:^|\/)\.netrc$/,                              reason: '.netrc contains credentials' },
  { level: 'high', id: 'npmrc',                  regex: /(?:^|\/)\.npmrc$/,                              reason: '.npmrc may contain auth tokens' },
  { level: 'high', id: 'pypirc',                 regex: /(?:^|\/)\.pypirc$/,                             reason: '.pypirc contains PyPI credentials' },
  { level: 'high', id: 'gem-creds',              regex: /(?:^|\/)\.gem\/credentials$/,                   reason: 'RubyGems credentials' },
  { level: 'high', id: 'vault-token',            regex: /(?:^|\/)(\.vault-token|vault-token)$/,          reason: 'Vault token file' },
  { level: 'high', id: 'keystore',               regex: /\.(keystore|jks)$/i,                            reason: 'Java keystore' },
  { level: 'high', id: 'htpasswd',               regex: /(?:^|\/)\.?htpasswd$/,                          reason: 'htpasswd contains hashed passwords' },
  { level: 'high', id: 'pgpass',                 regex: /(?:^|\/)\.pgpass$/,                             reason: 'PostgreSQL password file' },
  { level: 'high', id: 'my-cnf',                 regex: /(?:^|\/)\.my\.cnf$/,                            reason: 'MySQL config may contain password' },

  // STRICT
  { level: 'strict', id: 'database-config',      regex: /(?:^|\/)(?:config\/)?database\.(json|ya?ml)$/i, reason: 'Database config may contain passwords' },
  { level: 'strict', id: 'ssh-known-hosts',      regex: /(?:^|\/)\.ssh\/known_hosts$/,                   reason: 'SSH known_hosts reveals infrastructure' },
  { level: 'strict', id: 'gitconfig',            regex: /(?:^|\/)\.gitconfig$/,                          reason: '.gitconfig may contain credentials' },
  { level: 'strict', id: 'curlrc',               regex: /(?:^|\/)\.curlrc$/,                             reason: '.curlrc may contain auth' },
];

const ENV_FILE = /(?:^|\/)[\w.*-]*\.env(?:[.*][\w.*-]*)?$/i;
const SSH_KEY = /(?:^|\/)\.ssh\/id_(?![^/]*\.pub$)[^/]+$|(?:^|\/)id_(?:rsa|ed25519|ecdsa|dsa)$|\.key$|(?:^|\/)authorized_keys$/i;
const KINDS = [
  { id: 'env', level: 'critical', label: '.env file', test: (p) => ENV_FILE.test(p) && !isAllowlisted(p) },
  { id: 'ssh-key', level: 'critical', label: 'private key', test: (p) => SSH_KEY.test(p) },
  { id: 'aws-creds', level: 'critical', label: 'AWS credentials', test: (p) => /\.aws\/credentials$/i.test(p) },
  { id: 'secrets-file', level: 'high', label: 'secrets file', test: (p) => /(?:credentials?|secrets?)\.(?:json|ya?ml|toml)/i.test(p) },
  { id: 'netrc', level: 'high', label: '.netrc credentials', test: (p) => /(?:^|\/)\.netrc$/.test(p) },
];
const KEY_KINDS = KINDS.slice(0, 3);
const VERBS = {
  cat: { label: 'Reading', kinds: KINDS },
  source: { label: 'Sourcing', kinds: KINDS.slice(0, 1) },
  cp: { label: 'Copying', kinds: KEY_KINDS },
  mv: { label: 'Moving', kinds: KEY_KINDS },
  rm: { label: 'Deleting', kinds: KEY_KINDS },
  truncate: { label: 'Truncating', kinds: KEY_KINDS },
};

const READERS = new Set([
  'cat', 'less', 'more', 'head', 'tail', 'bat', 'batcat', 'view', 'nl', 'tac', 'awk', 'gawk', 'sed', 'rg', 'grep', 'egrep',
  'fgrep', 'ag', 'ack', 'cut', 'sort', 'uniq', 'strings', 'xxd', 'od', 'hexdump', 'base64', 'jq', 'yq', 'diff', 'cmp',
]);
const GIT_READ_SUBS = new Set(['show', 'cat-file', 'diff', 'log', 'blame']);
const PATTERN_FIRST = new Set(['rg', 'grep', 'egrep', 'fgrep', 'ag', 'ack', 'awk', 'gawk', 'sed', 'jq', 'yq']);

const LEVELS = { critical: 1, high: 2, strict: 3 };
const EMOJIS = { critical: '\u{1F510}', high: '\u{1F6E1}\uFE0F', strict: '\u26A0\uFE0F' };
const LOG_DIR = path.join(process.env.HOME, '.claude', 'hooks-logs');

function log(data) {
  try {
    if (!fs.existsSync(LOG_DIR)) fs.mkdirSync(LOG_DIR, { recursive: true });
    const file = path.join(LOG_DIR, `${new Date().toISOString().slice(0, 10)}.jsonl`);
    fs.appendFileSync(file, JSON.stringify({ ts: new Date().toISOString(), hook: 'protect-secrets', ...data }) + '\n');
  } catch {}
}

function isAllowlisted(filePath) {
  return filePath && ALLOWLIST.some(p => p.test(filePath));
}

function checkFilePath(filePath, safetyLevel = SAFETY_LEVEL) {
  if (!filePath || isAllowlisted(filePath) || !filePath.replace(NON_SECRET_PATH, '')) return { blocked: false, pattern: null };
  const threshold = LEVELS[safetyLevel] || 2;
  for (const p of SENSITIVE_FILES) {
    if (LEVELS[p.level] <= threshold && p.regex.test(filePath)) {
      return { blocked: true, pattern: p };
    }
  }
  return { blocked: false, pattern: null };
}

function findKind(args, kinds, { skipNonSecret }) {
  for (const arg of args) {
    // A token can carry a path in several forms: `<.env`, `--file=.env`, `{.env,a}`, `HEAD:.env`.
    const bare = arg.replace(/^[<>@]+/, '');
    for (const candidate of [bare, ...bare.split(/[{},=:]/)].filter(Boolean)) {
      if (skipNonSecret && !candidate.replace(NON_SECRET_PATH, '')) continue;
      const kind = kinds.find((k) => k.test(candidate));
      if (kind) return kind;
    }
  }
  return null;
}

function blockedBy(verb, kind) {
  return { blocked: true, pattern: { level: kind.level, id: `${verb}-${kind.id}`, reason: `${VERBS[verb].label} ${kind.label}` } };
}

function checkBashCommand(cmd, safetyLevel = SAFETY_LEVEL) {
  if (!cmd) return { blocked: false, pattern: null };
  const threshold = LEVELS[safetyLevel] || 2;
  const allowed = (kind) => LEVELS[kind.level] <= threshold;

  for (const c of commands(cmd)) {
    const [name, ...args] = c;
    const operands = args.filter((a) => !a.startsWith('-'));
    let verb = null;
    let targets = args;

    if (READERS.has(name) && !(name === 'sed' && args.some((a) => /^-[a-zA-Z]*i|^--in-place/.test(a)))) {
      verb = 'cat';
      if (PATTERN_FIRST.has(name)) {
        const pattern = args.findIndex((a) => /^(?:-e|--regexp|--expression)$/.test(a));
        targets = pattern >= 0 ? args.filter((_, i) => i !== pattern + 1) : operands.slice(1);
      }
    }
    else if (name === 'source' || name === '.') verb = 'source';
    else if (name === 'git' && GIT_READ_SUBS.has(git(c).sub)) {
      verb = 'cat';
      targets = git(c).args;
    } else if (name === 'cp' || name === 'mv') {
      verb = name;
      targets = operands.slice(0, -1);
    } else if (name === 'rm' || name === 'truncate') verb = name;
    else if (/^>/.test(name)) {
      verb = 'truncate';
      targets = [name, ...args];
    }

    if (verb) {
      const kind = findKind(targets, VERBS[verb].kinds.filter(allowed), { skipNonSecret: READ_VERBS.has(verb) });
      if (kind) return blockedBy(verb, kind);
    }

    if (args.some((a) => /\/proc\/[^/]*\/environ/.test(a)) || /\/proc\/[^/]*\/environ/.test(name)) {
      return { blocked: true, pattern: { level: 'high', id: 'proc-environ', reason: 'Reading process environment' } };
    }

    const bareDump = !c.piped && (
      ((name === 'printenv' || name === 'env') && !operands.length) ||
      (name === 'set' && !args.length) ||
      (name === 'export' && args.every((a) => a === '-p'))
    );
    if (bareDump && threshold >= LEVELS.high) {
      return { blocked: true, pattern: { level: 'high', id: 'env-dump', reason: 'Environment dump may expose secrets' } };
    }

    if (threshold >= LEVELS.strict && name === 'grep' && args.some((a) => /^-\w*[rR]|^--recursive/.test(a)) && /password|secret|api.?key|token|credential/i.test(args.join(' '))) {
      return { blocked: true, pattern: { level: 'strict', id: 'grep-password', reason: 'Grep for secrets may expose them' } };
    }
  }
  return { blocked: false, pattern: null };
}

function checkGrepGlob(glob, safetyLevel = SAFETY_LEVEL) {
  if (!glob) return { blocked: false, pattern: null };
  const sensitiveGlobs = [
    { level: 'critical', id: 'grep-glob-env',    regex: /^\*?\.env/i,              reason: 'Grep glob targets .env files' },
    { level: 'critical', id: 'grep-glob-pem',    regex: /^\*?\.pem$/i,             reason: 'Grep glob targets PEM files' },
    { level: 'critical', id: 'grep-glob-key',    regex: /^\*?\.key$/i,             reason: 'Grep glob targets key files' },
    { level: 'high',     id: 'grep-glob-secrets', regex: /^\*?(credentials|secrets)/i, reason: 'Grep glob targets secrets files' },
  ];
  const threshold = LEVELS[safetyLevel] || 2;
  for (const p of sensitiveGlobs) {
    if (LEVELS[p.level] <= threshold && p.regex.test(glob)) {
      return { blocked: true, pattern: p };
    }
  }
  return { blocked: false, pattern: null };
}

function check(toolName, toolInput, safetyLevel = SAFETY_LEVEL) {
  if (toolName === 'apply_patch') {
    for (const match of (toolInput?.command || '').matchAll(/^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$/gm)) {
      const result = checkFilePath(match[1].trim(), safetyLevel);
      if (result.blocked) return result;
    }
    return { blocked: false, pattern: null };
  }
  if (['Read', 'Edit', 'Write'].includes(toolName)) {
    return checkFilePath(toolInput?.file_path, safetyLevel);
  }
  if (toolName === 'Grep') {
    const pathResult = checkFilePath(toolInput?.path, safetyLevel);
    if (pathResult.blocked) return pathResult;
    return checkGrepGlob(toolInput?.glob, safetyLevel);
  }
  if (toolName === 'Bash') {
    return checkBashCommand(toolInput?.command, safetyLevel);
  }
  return { blocked: false, pattern: null };
}

async function main() {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;

  try {
    const data = JSON.parse(input);
    const { tool_name, tool_input, session_id, cwd, permission_mode } = data;

    if (!['Read', 'Edit', 'Write', 'Bash', 'Grep', 'apply_patch'].includes(tool_name)) {
      return console.log('{}');
    }

    const result = check(tool_name, tool_input);

    if (result.blocked) {
      const p = result.pattern;
      const target = tool_input?.file_path || tool_input?.command?.slice(0, 100);
      log({ level: 'BLOCKED', id: p.id, priority: p.level, tool: tool_name, target, session_id, cwd, permission_mode });

      const action = { Read: 'read', Edit: 'modify', Write: 'write to', Bash: 'execute', Grep: 'search', apply_patch: 'patch' }[tool_name];
      return console.log(JSON.stringify({
        hookSpecificOutput: {
          hookEventName: 'PreToolUse',
          permissionDecision: 'deny',
          permissionDecisionReason: `${EMOJIS[p.level]} [${p.id}] Cannot ${action}: ${p.reason}`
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
  module.exports = {
    SENSITIVE_FILES, ALLOWLIST, LEVELS, SAFETY_LEVEL,
    check, checkFilePath, checkBashCommand, checkGrepGlob, isAllowlisted,
  };
}
