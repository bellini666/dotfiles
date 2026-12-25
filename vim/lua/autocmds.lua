local function augroup(name)
  return vim.api.nvim_create_augroup("_my_augroup_" .. name, { clear = true })
end

-- Resize splits if window got resized
vim.api.nvim_create_autocmd({ "VimResized" }, {
  group = augroup("vim_resized"),
  callback = function()
    local current_tab = vim.fn.tabpagenr()
    vim.cmd("tabdo wincmd =")
    vim.cmd("tabnext " .. current_tab)
  end,
})

-- Highlight on yank
vim.api.nvim_create_autocmd("TextYankPost", {
  group = augroup("highlight_yank"),
  callback = function()
    vim.hl.hl_op()
  end,
})

local function restore_report()
  -- `:s///c` prints its summary only after the confirm prompt closes
  if vim.api.nvim_get_mode().mode:find("^[cr]") then
    vim.defer_fn(restore_report, 50)
  else
    vim.o.report = 9999
  end
end

-- Hide change reports ("5 lines yanked") except the ones from Ex commands such as :substitute
vim.api.nvim_create_autocmd("CmdlineLeave", {
  pattern = ":",
  group = augroup("report_ex_commands"),
  callback = function()
    vim.o.report = 2
    vim.schedule(restore_report)
  end,
})

-- Restore the last cursor position
vim.api.nvim_create_autocmd("BufReadPost", {
  group = augroup("restore_cursor"),
  callback = function(event)
    -- Wait for BufWinEnter, when the filetype is already detected
    vim.api.nvim_create_autocmd("BufWinEnter", {
      buf = event.buf,
      once = true,
      callback = function()
        if
          vim.bo.buftype ~= ""
          or vim.wo.diff
          or vim.tbl_contains({ "gitcommit", "gitrebase" }, vim.bo.filetype)
          or vim.fn.line(".") > 1
        then
          return
        end

        local line = vim.fn.line([['"]])
        if line >= 1 and line <= vim.fn.line("$") then
          vim.cmd([[normal! g`"zvzz]])
        end
      end,
    })
  end,
})

-- Auto create dir when saving a file, in case some intermediate directory does not exist
vim.api.nvim_create_autocmd({ "BufWritePre" }, {
  group = augroup("auto_create_dir"),
  callback = function(event)
    if event.match:match("^%w%w+:[\\/][\\/]") then
      return
    end
    ---@diagnostic disable-next-line: undefined-field
    local file = vim.uv.fs_realpath(event.match) or event.match
    vim.fn.mkdir(vim.fn.fnamemodify(file, ":p:h"), "p")
  end,
})

-- Setup file type options
vim.api.nvim_create_autocmd("FileType", {
  pattern = "*",
  group = augroup("file_type"),
  callback = function()
    require("options").setup_ft()
  end,
})

-- Setup file type options
vim.api.nvim_create_autocmd("BufRead", {
  pattern = "Tiltfile",
  group = augroup("tilt_ftype"),
  callback = function()
    vim.cmd("setf starlark")
  end,
})
