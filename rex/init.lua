-- Rex config: https://www.superlogical.com/rex/docs

local utils = require("utils")

rex.action({ name = "restart_agent", title = "Restart Agent", run = utils.restart_agent })

-- Rex exposes no selection API; copy-on-select puts the selection on the clipboard.
rex.action({
  name = "type_clipboard",
  title = "Type Clipboard in Split",
  run = function(ctx)
    local split, err = rex.session.new_split({
      anchor_id = ctx.block_id,
      direction = "horizontal",
      side = "after",
      focus = true,
      layout = utils.shell_layout([=[print -rz -- "$(pbpaste)"]=]),
    })
    if not split then
      error(err)
    end
  end,
})

-- Agents often end a path with a sentence's full stop, and long paths wrap onto several lines.
rex.action({
  name = "open_clipboard_path",
  title = "Open Clipboard Path in Float",
  run = function()
    local layer, err = rex.session.new_layer({
      bounds = { 0.05, 0.05, 0.9, 0.9 },
      focus = true,
      layout = utils.shell_layout([=[() {
  setopt localoptions extendedglob
  local f=${"$(pbpaste)"//[[:blank:]]#[$'\r\n']##[[:blank:]]#/}
  f=${${f##[[:space:]\`\'\"]#}%%[[:space:]\`\'\".:]#}
  [[ $f == '~/'* ]] && f=$HOME/${f#\~/}
  local line
  if [[ ! -f $f && $f == *:<->* ]]; then
    line=${${f#*:}%%[^0-9]*}
    f=${f%%:<->*}
  fi
  if [[ -f $f ]]; then vi ${line:+"+$line"} -- "$f" && exit; else print -u2 "not a file: $f"; fi
}]=]),
    })
    if not layer then
      error(err)
    end
  end,
})

rex.bind("ctrl+b>r", "restart_agent")
rex.bind("ctrl+b>x", "type_clipboard")
rex.bind("ctrl+b>e", "open_clipboard_path")

for _, dir in ipairs({ "left", "right", "up", "down" }) do
  rex.bind("ctrl+b>" .. dir, "pane.focus", { direction = dir })
  rex.bind("ctrl+b>shift+" .. dir, "pane.split", { direction = dir })
end

rex.bind("ctrl+b>ctrl+b", "pane.send_key", { key = "ctrl+b" })

rex.bind("cmd+l", "pane.view_activity")

-- neovim uses those
rex.unbind("alt+left")
rex.unbind("alt+right")
