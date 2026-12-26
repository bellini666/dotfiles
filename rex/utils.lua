local M = {}

local terminal = "com.superlogical.terminal"

function M.shell_layout(input)
  local process = rex.block.call(terminal, "process", {})
  local foreground = process and process.foreground

  return rex.layout.block({
    flavor = terminal .. ".shell",
    options = {
      cwd = foreground and foreground.cwd,
      initial_input = input .. "\n",
    },
  })
end

function M.restart_agent(ctx)
  local res, err = rex.block.call(terminal, "program_resume_records", {})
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
end

return M
