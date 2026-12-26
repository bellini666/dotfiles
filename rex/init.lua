-- Rex config: https://www.superlogical.com/rex/docs

local utils = require("utils")

local terminal = utils.terminal

rex.bind("ctrl+b>r", function(ctx)
  local res, err = rex.call(terminal .. ".program_resume_records", {
    session_id = ctx.session_id,
    block_id = ctx.block_id,
    args = {},
  })
  if not res then
    error(err)
  end

  local record
  for _, r in ipairs(res.records or {}) do
    if r.chosen then
      record = r
      break
    end
  end
  if not record then
    error("nothing to restart: Rex has no resume record for this pane")
  end
  if not record.trusted then
    error("not restarting an untrusted resume record: " .. (record.untrusted_reason or "unknown"))
  end

  local words = {}
  for i, arg in ipairs(record.command) do
    words[i] = "'" .. arg:gsub("'", [['\'']]) .. "'"
  end

  local env = {}
  for _, kv in ipairs(record.env or {}) do
    local k, v = kv:match("^([^=]+)=(.*)$")
    env[k] = v
  end

  -- Typed into a login shell, not run as the block's command, so `claude` resolves to the
  -- nono wrapper on PATH and quitting the agent leaves a shell, like a pane started by hand.
  local split, split_err = rex.session.new_split({
    anchor_id = ctx.block_id,
    direction = "horizontal",
    side = "after",
    focus = true,
    layout = rex.layout.block({
      flavor = terminal .. ".shell",
      options = {
        cwd = record.cwd,
        env = next(env) and env or nil,
        initial_input = table.concat(words, " ") .. "\n",
      },
    }),
  })
  if not split then
    error(split_err)
  end

  local closed, close_err =
    rex.call("block.close", { session_id = ctx.session_id, block_id = ctx.block_id })
  if not closed then
    error(close_err)
  end
  return true
end)

-- Rex exposes no selection API; copy-on-select puts the selection on the clipboard.
rex.bind("ctrl+b>x", function(ctx)
  return utils.split_shell(ctx, [=[print -rz -- "$(pbpaste)"]=])
end)

-- Agents often end a path with a sentence's full stop, and long paths wrap onto several lines.
rex.bind("ctrl+b>e", function(ctx)
  return utils.split_shell(
    ctx,
    [=[() {
  setopt localoptions extendedglob
  local f=${"$(pbpaste)"//[[:blank:]]#[$'\r\n']##[[:blank:]]#/}
  f=${${f##[[:space:]\`\'\"]#}%%[[:space:]\`\'\".]#}
  [[ $f == '~/'* ]] && f=$HOME/${f#\~/}
  if [[ -f $f ]]; then vi -- "$f" && exit; else print -u2 "not a file: $f"; fi
}]=]
  )
end)

for _, dir in ipairs({ "left", "right", "up", "down" }) do
  rex.bind("ctrl+b>" .. dir, "pane.focus", { direction = dir })
  rex.bind("ctrl+b>shift+" .. dir, "pane.split", { direction = dir })
end

rex.bind("ctrl+b>ctrl+b", "pane.send_key", { key = "ctrl+b" })

rex.bind("cmd+l", "pane.view_activity")

-- neovim uses those
rex.unbind("alt+left")
rex.unbind("alt+right")
