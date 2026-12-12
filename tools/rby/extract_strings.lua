-- The cart strings gen1recomp's own Gen 1 importer adds to data.text beside
-- the manifest's dialogue labels (the battle and Safari menus, the stat box,
-- the PC names, the naming-screen titles...): RomExtractor:extractText reads
-- them by symbol, and the engine prints them through RomText.
--
-- The repository's Gen 1 build extracts the dialogue with tools/
-- build_rom_data.py, which writes the manifest labels only; this script runs
-- the engine's Lua extractor on the same ROM and writes every other label it
-- returns, one "label<TAB>escaped text" row each (\\, \n, \r, \t escaped),
-- the format pipeline.gsc.rom_text.parse_rom_text_catalog reads.
local root, romPath, manifestName, outPath = ...
assert(root and romPath and manifestName and outPath,
  "usage: <gen1recomp_root> <rom> <manifest file name> <out.tsv>")

package.path = table.concat({ root .. "/?.lua", root .. "/?/init.lua", package.path }, ";")
love = require("tests.love_stub")

local Json = require("src.link.Json")
local RomExtractor = require("src.import.RomExtractor")

local function readFile(path, mode)
  local handle = assert(io.open(path, mode or "r"), "cannot open " .. path)
  local body = handle:read("*a")
  handle:close()
  return body
end

local manifest = Json.decode(readFile(root .. "/tools/" .. manifestName))
local dialogue = {}
for _, label in ipairs(manifest.text.labels) do dialogue[label] = true end

local extractor = RomExtractor.new(readFile(romPath, "rb"), manifest)
extractor.write = function() end
extractor.save = function() end
extractor.beginStage = function() end
extractor.tick = function() end

local texts = extractor:extractText()
texts = texts.texts or texts

local labels = {}
for label, value in pairs(texts) do
  if not dialogue[label] and type(value) == "string" then labels[#labels + 1] = label end
end
table.sort(labels)

local function escape(value)
  return (value:gsub("\\", "\\\\"):gsub("\n", "\\n"):gsub("\r", "\\r"):gsub("\t", "\\t"))
end

local out = assert(io.open(outPath, "w"))
for _, label in ipairs(labels) do out:write(label, "\t", escape(texts[label]), "\n") end
out:close()
io.write(("%d cart strings\n"):format(#labels))
