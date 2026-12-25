local blink = require("blink.cmp")

local function accept_inline_completion()
  return vim.lsp.inline_completion.get()
end

blink.setup({
  keymap = {
    preset = "enter",
    ["<C-CR>"] = { "accept", "fallback" },
    ["<Tab>"] = { "snippet_forward", "select_next", accept_inline_completion, "fallback" },
    ["<S-Tab>"] = { "snippet_backward", "select_prev", accept_inline_completion, "fallback" },
  },
  appearance = {
    nerd_font_variant = "mono",
  },
  sources = {
    default = { "lazydev", "lsp", "path", "snippets", "buffer" },
    providers = {
      lazydev = {
        name = "LazyDev",
        module = "lazydev.integrations.blink",
        score_offset = 100,
      },
      ripgrep = {
        module = "blink-ripgrep",
        name = "Ripgrep",
      },
    },
  },
  signature = { enabled = true, window = { border = "single" } },
  completion = {
    list = {
      selection = { preselect = false, auto_insert = true },
    },
    ghost_text = { enabled = true },
    documentation = { auto_show = true },
    menu = {
      auto_show = function(ctx)
        -- Autoshow for cmdline (except search)
        if ctx.mode == "cmdline" and not vim.tbl_contains({ "/", "?" }, vim.fn.getcmdtype()) then
          return true
        end
        return false
      end,
    },
  },
})
