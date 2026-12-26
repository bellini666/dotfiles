local M = {}

M.terminal = "com.superlogical.terminal"

function M.split_shell(ctx, input)
  local process = rex.block.call(M.terminal, "process", {})
  local foreground = process and process.foreground

  local split, err = rex.session.new_split({
    anchor_id = ctx.block_id,
    direction = "horizontal",
    side = "after",
    focus = true,
    layout = rex.layout.block({
      flavor = M.terminal .. ".shell",
      options = {
        cwd = foreground and foreground.cwd,
        initial_input = input .. "\n",
      },
    }),
  })
  if not split then
    error(err)
  end
end

return M
