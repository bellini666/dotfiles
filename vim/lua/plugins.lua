return {
  -- Theme
  {
    "rebelot/kanagawa.nvim",
    lazy = false,
    priority = 1000,
    config = function()
      ---@diagnostic disable-next-line: missing-fields
      require("kanagawa").setup({
        transparent = true,
        globalStatus = true,
        colors = {
          theme = {
            all = {
              ui = {
                bg_gutter = "none",
              },
            },
          },
        },
      })
      vim.cmd("colorscheme kanagawa")
    end,
  },

  -- Treesitter
  {
    "nvim-treesitter/nvim-treesitter",
    lazy = false,
    branch = "main",
    build = ":TSUpdate",
    dependencies = {
      {
        "nvim-treesitter/nvim-treesitter-textobjects",
        branch = "main",
      },
    },
    init = function()
      require("vim.treesitter.query").add_predicate("is-mise?", function(_, _, bufnr, _)
        local filepath = vim.api.nvim_buf_get_name(tonumber(bufnr) or 0)
        local filename = vim.fn.fnamemodify(filepath, ":t")
        return string.match(filename, ".*mise.*%.toml$") ~= nil
      end, { force = true })
    end,
    config = function()
      require("config.treesitter")
    end,
  },

  -- LSP
  {
    "neovim/nvim-lspconfig",
    event = "BufReadPost",
    dependencies = {
      "saghen/blink.cmp",
      "b0o/schemastore.nvim",
    },
    config = function()
      require("config.lsp")
    end,
  },
  {
    "folke/lazydev.nvim",
    ft = "lua",
    init = function()
      vim.g.lazydev_enabled = true
    end,
    opts = {
      library = {
        { path = "${3rd}/luv/library", words = { "vim%.uv" } },
        { path = "snacks.nvim", words = { "Snacks" } },
        { path = "lazy.nvim", words = { "LazyVim" } },
      },
    },
    dependencies = {
      "neovim/nvim-lspconfig",
    },
  },

  {
    "folke/snacks.nvim",
    priority = 1000,
    lazy = false,
    opts = function(_, opts)
      return vim.tbl_deep_extend("force", opts or {}, {
        bigfile = { enabled = true },
        git = { enabled = true },
        gitbrowse = { enabled = true },
        image = { enabled = true },
        -- input = { enabled = true },
        notifier = { enabled = true },
        rename = { enabled = true },
        picker = {
          enabled = true,
          actions = require("trouble.sources.snacks").actions,
          win = {
            input = {
              keys = {
                ["<c-q>"] = {
                  "trouble_open",
                  mode = { "n", "i" },
                },
              },
            },
          },
          formatters = {
            file = {
              truncate = 100,
            },
          },
        },
      })
    end,
  },
  {
    "folke/trouble.nvim",
    dependencies = {
      "nvim-tree/nvim-web-devicons",
    },
    lazy = true,
    opts = {
      auto_preview = false,
      modes = {
        diagnostics = {
          sort = { "severity", "pos", "filename", "message" },
        },
        snacks = {
          sort = { "pos", "filename", "severity", "message" },
        },
        snacks_files = {
          sort = { "pos", "filename", "severity", "message" },
        },
        quickfix = {
          sort = { "pos", "filename", "severity", "message" },
        },
        loclist = {
          sort = { "pos", "filename", "severity", "message" },
        },
      },
    },
  },
  {
    "jmbuhr/otter.nvim",
    dependencies = {
      "nvim-treesitter/nvim-treesitter",
    },
    config = function()
      -- otter still calls the names deprecated in Neovim 0.13
      vim.uri_from_bufnr = vim.uri.from_buf
      vim.uri_to_bufnr = vim.uri.to_buf

      vim.api.nvim_create_autocmd({ "FileType" }, {
        pattern = { "toml", "markdown" },
        group = vim.api.nvim_create_augroup("EmbedTomlMd", {}),
        callback = function()
          if vim.api.nvim_get_option_value("buftype", { buf = 0 }) ~= "nofile" then
            require("otter").activate()
          end
        end,
      })
    end,
  },

  -- Completion
  {
    "windwp/nvim-autopairs",
    event = "InsertEnter",
    opts = {
      disable_in_macro = true,
      check_ts = true,
    },
  },
  {
    "saghen/blink.cmp",
    dependencies = {
      "rafamadriz/friendly-snippets",
      "mikavilpas/blink-ripgrep.nvim",
    },
    event = "InsertEnter",
    version = "*",
    config = function()
      require("config.blink")
    end,
  },

  -- Testing
  {
    "nvim-neotest/neotest",
    lazy = true,
    dependencies = {
      "nvim-lua/plenary.nvim",
      "nvim-treesitter/nvim-treesitter",
      "nvim-neotest/nvim-nio",
      "nvim-neotest/neotest-python",
    },
    config = function()
      require("config.neotest")
    end,
  },

  -- UI
  {
    "nvim-lualine/lualine.nvim",
    dependencies = {
      "nvim-tree/nvim-web-devicons",
      "neovim/nvim-lspconfig",
    },
    config = function()
      require("config.statusline")
    end,
  },
  {
    "Bekaboo/dropbar.nvim",
    opts = {
      menu = {
        preview = false,
      },
    },
  },
  {
    "xiyaowong/virtcolumn.nvim",
  },
  {
    "sindrets/winshift.nvim",
    cmd = "WinShift",
  },
  {
    "anuvyklack/windows.nvim",
    dependencies = {
      "anuvyklack/middleclass",
    },
    config = true,
  },

  -- File browsing
  {
    "nvim-neo-tree/neo-tree.nvim",
    version = "*",
    dependencies = {
      "nvim-lua/plenary.nvim",
      "nvim-tree/nvim-web-devicons",
      "MunifTanjim/nui.nvim",
    },
    cmd = "Neotree",
    init = function()
      vim.g.neo_tree_remove_legacy_commands = 1
    end,
    opts = function(_, opts)
      opts.close_if_last_window = true
      opts.filesystem = {
        follow_current_file = {
          enabled = true,
        },
      }

      local function on_move(data)
        Snacks.rename.on_rename_file(data.source, data.destination)
      end
      local events = require("neo-tree.events")
      opts.event_handlers = opts.event_handlers or {}
      vim.list_extend(opts.event_handlers, {
        { event = events.FILE_MOVED, handler = on_move },
        { event = events.FILE_RENAMED, handler = on_move },
      })
    end,
  },

  -- Language specific
  {
    "mrcjkb/rustaceanvim",
    version = "*",
    lazy = false,
  },
  {
    "toppair/peek.nvim",
    build = "deno task --quiet build:fast",
    ft = "markdown",
    config = function()
      require("peek").setup()
      vim.api.nvim_create_user_command("PeekOpen", require("peek").open, {})
      vim.api.nvim_create_user_command("PeekClose", require("peek").close, {})
    end,
  },
  {
    "MeanderingProgrammer/render-markdown.nvim",
    ft = { "markdown" },
  },

  -- Text editing
  {
    "folke/which-key.nvim",
    event = "VeryLazy",
    init = function()
      vim.o.timeout = true
      vim.o.timeoutlen = 500
    end,
    opts = {
      plugins = {
        spelling = {
          enabled = false,
        },
      },
    },
  },
  {
    "tpope/vim-repeat",
    keys = { "." },
  },
  {
    "lewis6991/gitsigns.nvim",
    event = "BufReadPost",
    opts = {
      signcolumn = false,
      current_line_blame = true,
      current_line_blame_opts = {
        delay = 500,
      },
    },
  },
  {
    "wakatime/vim-wakatime",
    event = "VeryLazy",
  },
  {
    "folke/flash.nvim",
    event = "VeryLazy",
    opts = {
      modes = {
        search = {
          enabled = false,
        },
      },
    },
  },
  {
    "MagicDuck/grug-far.nvim",
    keys = { "<leader>rr" },
    config = true,
  },
  {
    "kylechui/nvim-surround",
    event = "BufReadPost",
    init = function()
      vim.g.nvim_surround_no_normal_mappings = true
    end,
    opts = {},
  },
}
