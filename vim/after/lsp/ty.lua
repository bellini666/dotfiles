local utils = require("utils")

---@type vim.lsp.Config
return {
  before_init = function(_, config)
    local python_path = utils.find_python()
    -- find_python falls back to a bare "python3", which ty rejects as an environment
    if vim.startswith(python_path, "/") then
      utils.ensure_tables(config, "settings", "ty", "configuration", "environment")
      config.settings.ty.configuration.environment.python = python_path
    end
  end,
  settings = {
    ty = {
      diagnosticMode = "workspace",
      experimental = {
        rename = true,
        autoImport = true,
      },
    },
  },
}
