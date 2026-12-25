require("lualine").setup({
  options = {
    theme = "kanagawa",
    globalstatus = true,
    always_show_tabline = false,
    component_separators = { left = "｜", right = "｜" },
  },
  sections = {
    lualine_a = { "mode" },
    lualine_b = { "branch", "diff", "diagnostics" },
    lualine_c = {
      { "filename", path = 1 },
    },
    lualine_x = {
      {
        require("lazy.status").updates,
        cond = require("lazy.status").has_updates,
        color = { fg = "#ff9e64" },
      },
      {
        "lsp_status",
        symbols = {
          spinner = { "⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏" },
          done = "✓",
          separator = " | ",
        },
        ignore_lsp = { "copilot" },
      },
    },
    lualine_y = {
      "encoding",
      "fileformat",
      "filetype",
      "searchcount",
      "progress",
    },
  },
  tabline = {
    lualine_a = {
      {
        "tabs",
        mode = 2, -- tab number and name
        max_length = function()
          return vim.o.columns
        end,
      },
    },
  },
  extensions = {
    "neo-tree",
    "lazy",
    "trouble",
  },
})
