#!/usr/bin/env node
// Lint Prose - PreToolUse hook for Edit/Write/MultiEdit/Bash.
// Denies edits whose comments, and git/gh/glab messages whose bodies, contain AI-writing tells.
// Rules live in skills/humanizer/scripts/prose-lint.js. Set PROSE_LINT=off to skip for a session.

const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { lint, format } = require(path.resolve(__dirname, '../../skills/humanizer/scripts/prose-lint.js'));
const { commands, git } = require('../lib/shell.js');

const LOG_DIR = path.join(process.env.HOME, '.claude', 'hooks-logs');
const PROSE_FILES = /\.(md|mdx|rst|txt|adoc)$/i;
// These files list the banned words on purpose.
// Plans, scratchpads and memory are working notes, never posted.
const SKIP_PATHS = /\/(AGENTS|CLAUDE)\.md$|\/humanizer\/|lint-prose\.js$|\/\.claude\/(?:plans|memory)\/|\/claude-\d+\/.*\/scratchpad\/|\/\.claude\/projects\/[^/]+\/memory\//;
// core:create-mr posts through the API because core's safety hook denies `glab mr create`.
const MR_API_WRITE = /glab\s+api\b(?=[^\n]*\b(?:POST|PUT)\b|[^\n]*\s(?:-f|-F|--field|--raw-field)[\s=])(?=[^\n]*merge_requests)/i;
const MR_API_BODY = /merge_requests(?:\/\d+)?["']?(?:\s|$)/;
const MR_API_CREATE = /merge_requests["']?(?:\s|$)/;
const MR_API_PUT = /\bPUT\b/i;
// Only text posted to others (PR/MR bodies, changelogs) gets the old-behavior and what-was-not-done rules.
const CHANGELOG = /(?:^|\/)CHANGELOG[^/]*$/i;
const PR_TEMPLATE_FILES = ['pull_request_template.md', 'PULL_REQUEST_TEMPLATE.md'];
const HEADING = /^#{1,6}\s+\S/;
const headingText = (line) => line.replace(/^#+\s*/, '').trim().toLowerCase();
const TEST_EVIDENCE = /\b(test plan|tests? pass(?:ed|es|ing)? locally|ruff (?:is )?clean|mypy (?:is )?clean)\b/i;
const COMMIT_SEGMENT = /\bgit\s+commit\b(?:[^&;|"']|"(?:[^"\\]|\\.)*"|'[^']*')*/g;
const OPT_OUT = /(?:^|[;&|\n]\s*)PROSE_LINT=off\s+(?:git\s+commit|gh\s|glab\s)/;
const FOOTER = /Co-Authored-By: 🤖 [^\n]+ \[(?:Claude Code|Codex)\]\(https:\/\/(?:claude\.com\/claude-code|openai\.com\/codex\/?)\), reviewed by the author/;

function log(data) {
  try {
    if (!fs.existsSync(LOG_DIR)) fs.mkdirSync(LOG_DIR, { recursive: true });
    const file = path.join(LOG_DIR, `${new Date().toISOString().slice(0, 10)}.jsonl`);
    fs.appendFileSync(file, JSON.stringify({ ts: new Date().toISOString(), ...data }) + '\n');
  } catch {}
}

function messageText(cmd, cwd) {
  const parts = [];
  for (const m of cmd.matchAll(/<<-?\s*['"]?(\w+)['"]?\n([\s\S]*?)\n\s*\1\b/g)) parts.push(m[2]);
  for (const m of cmd.matchAll(/(?:^|\s)(?:-m|--message|-b|--body|-t|--title|-d|--description)(?:=|\s+)(?:"((?:[^"\\]|\\.)*)"|'([^']*)')/g)) parts.push(m[1] ?? m[2]);
  for (const m of cmd.matchAll(/(?:^|\s)(?:-F|--body-file|--description-file|--file)(?:=|\s+)(\S+)/g)) {
    try { parts.push(fs.readFileSync(path.resolve(cwd || '.', m[1].replace(/^["']|["']$/g, '')), 'utf8')); } catch {}
  }
  for (const m of cmd.matchAll(/(?:-f|--field|--raw-field)[\s=]+(?:"(?:title|description)=((?!\$\()(?:[^"\\]|\\.)*)"|'(?:title|description)=([^']*)')/g)) parts.push(m[1] ?? m[2]);
  for (const m of cmd.matchAll(/(?:title|description)=(?:\$\(cat\s+["']?|@)([^"')\s]+)/g)) {
    const variable = m[1].match(/^\$\{?(\w+)\}?$/);
    const assigned = variable && cmd.match(new RegExp(`(?:^|[\\s;&])${variable[1]}=["']?([^"'\\s;&$]+)`));
    if (variable && !assigned) continue;
    try { parts.push(fs.readFileSync(path.resolve(cwd || '.', assigned ? assigned[1] : m[1]), 'utf8')); } catch {}
  }
  for (const m of cmd.matchAll(/printf\s+'%s'\s+"((?:[^"\\]|\\.)*)"\s*>/g)) parts.push(m[1]);
  return parts.join('\n');
}

function markdownIn(dir) {
  try {
    return fs.readdirSync(dir).filter((f) => f.endsWith('.md')).map((f) => path.join(dir, f));
  } catch {
    return [];
  }
}

function testEvidence(text, cwd) {
  let headings = null;
  for (const line of text.split('\n')) {
    for (const m of line.matchAll(new RegExp(TEST_EVIDENCE.source, 'gi'))) {
      if (m[0].toLowerCase() === 'test plan' && HEADING.test(line)) {
        if (!headings) {
          let top;
          try {
            top = execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: cwd || '.', encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
          } catch {
            return m[0];
          }

          const files = [];
          for (const dir of ['.github', 'docs', '.']) {
            for (const name of PR_TEMPLATE_FILES) files.push(path.join(top, dir, name));
            files.push(...markdownIn(path.join(top, dir, 'PULL_REQUEST_TEMPLATE')));
          }
          files.push(...markdownIn(path.join(top, '.gitlab', 'merge_request_templates')));

          headings = new Set();
          for (const file of files) {
            try {
              for (const row of fs.readFileSync(file, 'utf8').split('\n')) if (HEADING.test(row)) headings.add(headingText(row));
            } catch {}
          }
        }
        if (headings.has(headingText(line))) continue;
      }
      return m[0];
    }
  }
  return null;
}

function check({ tool_name, tool_input, cwd }) {
  if (tool_name === 'Bash') {
    const cmd = (tool_input?.command || '').replace(/\\\r?\n\s*/g, ' ');
    const cmds = commands(cmd);
    const isGh = (c, kinds, verbs) => c[0] === 'gh' && kinds.includes(c[1]) && verbs.includes(c[2]);
    const isGlab = (c, kinds, verbs) => c[0] === 'glab' && kinds.includes(c[1]) && verbs.includes(c[2]);
    const commit = cmds.some((c) => c[0] === 'git' && git(c).sub === 'commit');
    const prCreate = cmds.some((c) => isGh(c, ['pr'], ['create']) || isGlab(c, ['mr'], ['create']));
    const prBody = prCreate || cmds.some((c) => isGh(c, ['pr'], ['edit']) || isGlab(c, ['mr'], ['update']));
    const note = cmds.some((c) => isGh(c, ['pr', 'issue'], ['create', 'edit', 'comment', 'review']) || isGlab(c, ['mr', 'issue'], ['create', 'update', 'note', 'comment']));
    const api = cmds.filter((c) => c[0] === 'glab' && c[1] === 'api').map((c) => c.join(' ')).find((c) => MR_API_WRITE.test(c)) || '';
    const mrWrite = Boolean(api);
    if (OPT_OUT.test(cmd) || !(commit || prBody || note || mrWrite)) return [];
    const dir = cmds.reduce((d, c) => (c[0] === 'cd' && c[1] ? path.resolve(d, c[1].replace(/^~(?=\/|$)/, process.env.HOME)) : d), cwd || '.');
    const text = messageText(cmd, dir);
    const prText = messageText(cmd.replace(COMMIT_SEGMENT, ''), dir);
    const posted = prBody || (mrWrite && MR_API_BODY.test(api));
    const findings = lint(text, 'commit');
    if (posted) findings.push(...lint(prText, 'prose'));
    if ((prCreate || (mrWrite && MR_API_CREATE.test(api) && !MR_API_PUT.test(api))) && prText && !FOOTER.test(prText)) findings.push({ line: 0, rule: 'pr-footer', match: 'body must end with the model and client attribution from AGENTS.md' });
    const evidence = posted && testEvidence(prText, dir);
    if (evidence) findings.push({ line: 0, rule: 'test-evidence', match: evidence });
    if (mrWrite && !text && /(?:title|description)=/.test(api)) findings.push({ line: 0, rule: 'unreadable-body', match: 'write the body in a heredoc in this command so it can be checked' });
    const seen = new Set();
    return findings.filter((f) => !seen.has(f.rule + f.match) && seen.add(f.rule + f.match));
  }

  let edits = [{
    file: tool_input?.file_path || '',
    texts: [tool_input?.new_string, tool_input?.content, ...(tool_input?.edits || []).map((e) => e.new_string)].filter(Boolean),
  }];
  if (tool_name === 'apply_patch') {
    edits = [];
    for (const line of (tool_input?.command || '').split('\n')) {
      const header = line.match(/^\*\*\* (?:Add|Update|Delete) File: (.+)$/);
      if (header) edits.push({ file: header[1].trim(), texts: [] });
      else if (line.startsWith('*** Move to: ') && edits.length) edits[edits.length - 1].file = line.slice('*** Move to: '.length).trim();
      else if (line.startsWith('+') && edits.length) edits[edits.length - 1].texts.push(line.slice(1));
    }
  }

  return edits.flatMap(({ file, texts }) => {
    if (SKIP_PATHS.test(path.resolve(cwd || '.', file))) return [];
    const mode = PROSE_FILES.test(file) ? (CHANGELOG.test(file) ? 'prose' : 'doc') : 'comment';
    return lint(texts.join('\n'), mode);
  });
}

async function main() {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  if (process.env.PROSE_LINT === 'off') return console.log('{}');

  try {
    const data = JSON.parse(input);
    const findings = check(data);
    if (!findings.length) return console.log('{}');

    log({ level: 'BLOCKED', id: 'prose-lint', tool: data.tool_name, file: data.tool_input?.file_path, findings, session_id: data.session_id, cwd: data.cwd });
    console.log(JSON.stringify({
      hookSpecificOutput: {
        hookEventName: 'PreToolUse',
        permissionDecision: 'deny',
        permissionDecisionReason: `prose lint rejected this text. Rewrite the flagged parts (describe current state, plain words, no em dashes) and retry. Only if the user asked to skip this check, prefix the command with PROSE_LINT=off.\n${format(findings.slice(0, 8))}`,
      },
    }));
  } catch (e) {
    log({ level: 'ERROR', id: 'prose-lint', error: e.message });
    console.log('{}');
  }
}

if (require.main === module) {
  main();
} else {
  module.exports = { check, messageText };
}
