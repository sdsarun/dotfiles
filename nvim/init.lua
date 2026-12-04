-- Minimal Neovim config. No plugins.
vim.g.mapleader = " "

local o = vim.opt
o.number = true
o.relativenumber = true
o.ignorecase = true
o.smartcase = true
o.expandtab = true
o.shiftwidth = 2
o.tabstop = 2
o.splitbelow = true
o.splitright = true
o.scrolloff = 4
o.undofile = true

-- transparent background
vim.cmd("highlight Normal guibg=NONE ctermbg=NONE")

vim.keymap.set("n", "<Esc>", "<cmd>nohlsearch<cr>")
vim.keymap.set("n", "<leader>e", "<cmd>Lexplore<cr>", { desc = "File explorer" })

local group = vim.api.nvim_create_augroup("user", { clear = true })
local function on(event, callback)
  vim.api.nvim_create_autocmd(event, { group = group, callback = callback })
end

-- copy yanks (not deletes) to the system clipboard
on("TextYankPost", function()
  local e = vim.v.event
  if e.operator == "y" and (e.regname == "" or e.regname == '"') and vim.fn.has("clipboard") == 1 then
    vim.fn.setreg("+", e.regcontents, e.regtype)
  end
  (vim.hl or vim.highlight).on_yank()
end)

-- don't continue comments onto new lines
on("FileType", function()
  vim.opt_local.formatoptions:remove({ "c", "r", "o" })
end)

-- reload files changed outside Neovim
on({ "FocusGained", "BufEnter" }, function()
  if vim.fn.mode() ~= "c" then
    vim.cmd("checktime")
  end
end)
