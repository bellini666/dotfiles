#!/usr/bin/env node
// Prose lint shared by the humanizer skill and the lint-prose PreToolUse hook.
// Usage: node prose-lint.js [--mode comment|prose|commit] [file]   (reads stdin without a file)
// Modes: comment = only comment lines and docstrings; prose = every line; commit = prose minus old-behavior rules;
// doc = high-precision rules only, for docs that are not posted to others.

const fs = require('fs');

const RULES = [
  { id: 'em-dash', modes: ['comment', 'prose', 'commit', 'doc'], regex: /—|\s–\s/g },
  { id: 'curly-quotes', modes: ['prose', 'commit', 'doc'], regex: /[“”‘’]/g },
  {
    id: 'old-behavior',
    modes: ['comment', 'prose'],
    regex: /\b(previously|used to (?:be|have|do|use|call|return|rely)|now (?:uses|calls|returns|does|handles|supports|relies)|renamed from|moved from|instead of the (?:old|previous)|before this (?:change|pr|mr|commit)|this (?:change|pr|mr|commit)|the old (?:behaviou?r|implementation|approach|way))\b/gi,
  },
  {
    id: 'what-was-not-done',
    modes: ['prose'],
    regex: /\b(untouched|retained|we did(?:n't| not)|left as[- ]is|does not (?:change|touch|affect)|no (?:behaviou?r(?:al)?|functional) changes?|(?:remains?|stays?) the same)\b/gi,
  },
  {
    id: 'fancy-register',
    modes: ['prose', 'commit', 'doc'],
    regex: /\b(quietly|load-bearing|delve|leverages?|leveraging|seamless(?:ly)?|robust(?:ly|ness)?|comprehensive(?:ly)?|it(?:'s| is) worth noting|notably|importantly|crucial(?:ly)?|pivotal|streamlines?|streamlining)\b/gi,
  },
  {
    id: 'not-x-but-y',
    modes: ['prose', 'commit', 'doc'],
    regex: /\bnot (?:just|only|merely) \w+[^.\n]{0,60}\bbut\b|\bit'?s not \w+[^.\n]{0,40}, it'?s\b|\b(?:this|that|it) (?:does not|doesn't) mean\b[^.\n]{0,80}[.;]\s+(?:it|this|that) means\b/gi,
  },
  {
    id: 'closer',
    modes: ['prose', 'commit', 'doc'],
    // Whole sentences only: "must read that again from disk" is ordinary technical text.
    regex: /(?<=^\s*|[.!?]\s+)(that distinction matters|that(?:'s| is) the real win|let that sink in|read that again)(?=[.!]?\s*$|[.!]\s)/gi,
  },
  {
    id: 'chatbot',
    modes: ['prose', 'commit', 'doc'],
    regex: /\b(great question|great catch|i hope this helps|let me know if|you'?re absolutely right|happy to help)\b/gi,
  },
  {
    id: 'staged-part',
    modes: ['prose', 'commit', 'doc'],
    // "new" is left out: "the new part is uploaded" is literal in multipart code.
    regex: /\bthe (?:hard|tricky|interesting|key|important|real) part (?:is|was|here is)\b|\bthe part (?:that matters|worth \w+)\b/gi,
  },
  {
    id: 'about-the-document',
    modes: ['prose', 'doc'],
    regex: /\b(?:flagged|marked) (?:rather than|instead of) guessed\b|\bthis (?:section|document|doc|page) is (?:organized|structured|ordered) by\b/gi,
  },
];

const COMMENT_PREFIX = /^\s*(#(?!!)|\/\/|\/\*+|\*|--|<!--|;)\s?(.*)$/;
const TRAILING_COMMENT = /\s(?:#(?!!)|\/\/)\s(.*)$/;
const TRIPLE_QUOTE = /"""|'''/g;

function commentText(line, inDocstring) {
  if (inDocstring) return line;
  const full = line.match(COMMENT_PREFIX);
  if (full) return full[2];
  const trailing = line.match(TRAILING_COMMENT);
  return trailing ? trailing[1] : null;
}

function lint(text, mode = 'prose') {
  const rules = RULES.filter((r) => r.modes.includes(mode));
  const findings = [];
  let inDocstring = false;

  text.split('\n').forEach((line, i) => {
    let subject = line;
    if (mode === 'comment') {
      subject = commentText(line, inDocstring);
      if ((line.match(TRIPLE_QUOTE) || []).length % 2 === 1) inDocstring = !inDocstring;
      if (subject === null) return;
    }
    for (const rule of rules) {
      for (const m of subject.matchAll(rule.regex)) {
        findings.push({ line: i + 1, rule: rule.id, match: m[0].trim() });
      }
    }
  });

  return findings;
}

function format(findings) {
  return findings.map((f) => `line ${f.line} [${f.rule}]: "${f.match}"`).join('\n');
}

if (require.main === module) {
  const args = process.argv.slice(2);
  const modeIdx = args.indexOf('--mode');
  const mode = modeIdx === -1 ? 'prose' : args[modeIdx + 1];
  const file = args.filter((a, i) => a !== '--mode' && i !== modeIdx + 1)[0];
  const text = fs.readFileSync(file || 0, 'utf8');
  const findings = lint(text, mode);
  if (findings.length) {
    console.log(format(findings));
    process.exit(1);
  }
} else {
  module.exports = { RULES, lint, format };
}
