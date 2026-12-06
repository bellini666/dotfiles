// Shell command splitter shared by the PreToolUse guards. It is a word splitter for accident guards, not a shell parser.

const WRAPPERS = new Set(['sudo', 'command', 'time', 'exec', 'nohup', 'env', 'nice', 'timeout', 'xargs', 'if', 'then', 'do', 'while', 'until', 'else', '!', '{']);
const WRAPPER_VALUE_FLAGS = {
  sudo: ['-u', '-g'], env: ['-u'], nice: ['-n'], timeout: ['-s', '-k', '--signal', '--kill-after'],
  xargs: ['-I', '-n', '-P', '-L', '-d', '-E', '-s', '-a'],
};
const SHELLS = new Set(['sh', 'bash', 'zsh']);
const GIT_OPTIONS_WITH_VALUE = new Set(['-C', '-c', '--git-dir', '--work-tree', '--namespace']);

function stripHeredocs(cmd) {
  return cmd.replace(/(<<-?\s*['"]?(\w+)['"]?[^\n]*\n)[\s\S]*?(\n\s*\2\b)/g, '$1$3');
}

function tokenize(cmd) {
  const text = stripHeredocs(cmd.replace(/\\\r?\n\s*/g, ' ')).replace(/\d*[<>]&\d+/g, ' ');
  const segments = [];
  let tokens = [];
  let word = '';
  let inWord = false;
  let quote = null;

  const endWord = () => {
    if (inWord) tokens.push(word);
    word = '';
    inWord = false;
  };
  const endSegment = (sep) => {
    endWord();
    if (tokens.length) segments.push({ tokens, sep });
    else if (segments.length) segments[segments.length - 1].sep ||= sep;
    tokens = [];
  };

  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote === "'") {
      if (c === "'") quote = null;
      else word += c;
    } else if (quote === '"') {
      if (c === '"') quote = null;
      else if (c === '\\' && '"\\$`'.includes(text[i + 1])) word += text[++i];
      else word += c;
    } else if (c === "'" || c === '"') {
      quote = c;
      inWord = true;
    } else if (c === '\\') {
      word += text[++i] ?? '';
      inWord = true;
    } else if (c === '#' && !inWord) {
      while (i + 1 < text.length && text[i + 1] !== '\n') i++;
    } else if (c === ' ' || c === '\t') {
      endWord();
    } else if (';&|\n()`'.includes(c)) {
      const double = (c === '&' || c === '|') && text[i + 1] === c;
      if (double) i++;
      endSegment(double ? c + c : c);
    } else {
      word += c;
      inWord = true;
    }
  }
  endSegment('');
  return segments;
}

// The tokenizer keeps double-quoted text as one word, but $(...) and backticks inside it still run.
function quotedSubstitutions(cmd) {
  const found = [];
  let quote = null;
  for (let i = 0; i < cmd.length; i++) {
    const c = cmd[i];
    if (c === '\\' && quote !== "'") i++;
    else if (quote === "'") { if (c === "'") quote = null; }
    else if (c === '"') quote = quote ? null : '"';
    else if (c === "'" && !quote) quote = "'";
    else if (quote === '"' && c === '$' && cmd[i + 1] === '(') {
      let depth = 0;
      let j = i + 1;
      for (; j < cmd.length; j++) {
        if (cmd[j] === '(') depth++;
        else if (cmd[j] === ')' && --depth === 0) break;
      }
      found.push(cmd.slice(i + 2, j));
      i = j;
    } else if (quote === '"' && c === '`') {
      const end = cmd.indexOf('`', i + 1);
      if (end < 0) break;
      found.push(cmd.slice(i + 1, end));
      i = end;
    }
  }
  return found;
}

function commands(cmd, depth = 0) {
  const segments = tokenize(cmd);
  const out = [];
  let previous = null;

  segments.forEach(({ tokens, sep }, index) => {
    let i = 0;
    let wrapper = null;
    let sudo = false;
    while (i < tokens.length && (/^\w+=/.test(tokens[i]) || WRAPPERS.has(tokens[i]))) {
      if (WRAPPERS.has(tokens[i])) {
        wrapper = tokens[i];
        sudo ||= wrapper === 'sudo';
        i++;
        while (i < tokens.length && tokens[i].startsWith('-')) i += WRAPPER_VALUE_FLAGS[wrapper]?.includes(tokens[i]) ? 2 : 1;
        if (wrapper === 'timeout' && i < tokens.length) i++;
      } else {
        i++;
      }
    }

    let command = tokens.slice(i);
    if (!command.length && wrapper === 'env') command = ['env'];
    if (!command.length) {
      previous = null;
      return;
    }

    command[0] = command[0].replace(/^.*\/(?=.)/, '');
    command.sudo = sudo;
    command.prev = index > 0 && segments[index - 1].sep === '|' ? previous : null;
    command.piped = sep === '|';
    previous = command;
    out.push(command);

    if (SHELLS.has(command[0]) && command[1] === '-c' && command[2] && depth < 3) out.push(...commands(command[2], depth + 1));
  });

  if (depth < 3) for (const inner of quotedSubstitutions(stripHeredocs(cmd))) out.push(...commands(inner, depth + 1));
  return out;
}

function git(command) {
  let i = 1;
  while (i < command.length && command[i].startsWith('-')) i += GIT_OPTIONS_WITH_VALUE.has(command[i]) ? 2 : 1;
  return { sub: command[i], args: command.slice(i + 1) };
}

module.exports = { commands, git };
