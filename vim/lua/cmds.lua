vim.cmd([[command Format :lua require("utils").lsp_format({force = true})]])
-- `:w` without the file info popup. Not before a space, since `:silent w !cmd` hides the output.
vim.cmd(
  [[cnoreabbrev <expr> w getcmdtype() == ":" && getcmdline() ==# "w" && v:char !=# " " ? "silent w" : "w"]]
)
vim.cmd([[command TSReload :write | edit]])
vim.cmd([[command LineDiff :lua require("gitsigns").blame_line({full=true})]])
vim.cmd([[command GitBrowse :lua Snacks.gitbrowse()]])
