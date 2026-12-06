local M = {}

M.terminal = "com.superlogical.terminal"

function M.split_shell(ctx, input)
  local split, err = rex.session.new_split({
    anchor_id = ctx.block_id,
    direction = "horizontal",
    side = "after",
    focus = true,
    layout = rex.layout.block({
      flavor = M.terminal .. ".shell",
      options = { initial_input = input .. "\n" },
    }),
  })
  if not split then
    error(err)
  end
  return true
end

return M
