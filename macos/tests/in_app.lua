-- Runs inside the real app, loaded by mac_entry.lua when tool.py sets
-- POB_MAC_TEST. Reports to POB_MAC_TEST_OUT, one "key=value" per line, ending
-- with result=ok or result=fail, then quits.
--
--   POB_MAC_TEST_MODE=boot     start, build a character, exercise the host API
--   POB_MAC_TEST_MODE=update   take the update on offer, restart, check again
--   POB_MAC_TEST_MODE=newhost  be told that the update needs a newer app
--
-- The update restarts Lua, so this file runs twice in that mode; which half it
-- is in is read back from the report.

local outPath = os.getenv("POB_MAC_TEST_OUT")
local mode = os.getenv("POB_MAC_TEST_MODE")

local function report(key, value)
	local f = assert(io.open(outPath, "a"))
	f:write(key, "=", (tostring(value):gsub("\n", " | ")), "\n")
	f:close()
end
local function reported(key)
	local f = io.open(outPath, "r")
	local text = f and f:read("*a") or ""
	if f then f:close() end
	return ("\n" .. text):match("\n" .. key .. "=([^\n]*)")
end
report("started", mode)

-- The engine stops drawing a window without focus unless a sub-script runs. It
-- ends them through a debug hook, which compiled code would not call.
LaunchSubScript([[
	jit.off()
	local socket = require("socket")
	while true do
		socket.sleep(0.1)
	end
]], "", "")

local done = false
local function finish(ok, why)
	if done then return end
	done = true
	if why then report("reason", why) end
	report("result", ok and "ok" or "fail")
	Exit()
end
local function check(ok, why)
	if not ok then error(why, 0) end
end

local function checkHost()
	local text = ("Path of Building "):rep(200)
	check(Inflate(Deflate(text)) == text, "Deflate/Inflate round trip")
	local gz = Deflate(text, true)
	check(gz and gz:sub(1, 2) == "\31\139", "Deflate(data, true) is not gzip")
	check(Inflate(gz) == text, "gzip round trip")
	check(require("lua-utf8").len("né") == 2, "lua-utf8")
	check(require("lcurl.safe").easy(), "lcurl")
	check(require("lzip"), "lzip")
	check(require("socket").gettime() > 0, "socket")
	check(DrawStringWidth(16, "VAR", "Path of Building") > 0, "fonts are missing")
	check(jit.status(), "the JIT is off")
end

-- One step per call, a few frames apart, so that each tab is really drawn.
local bootSteps = {
	function()
		checkHost()
		check(main.mode == "BUILD", "expected a new build to be open, mode is " .. tostring(main.mode))
		report("userPath", main.userPath)
	end,
	function() main.modes.BUILD.viewMode = "SKILLS" end,
	function() main.modes.BUILD.viewMode = "ITEMS" end,
	function() main.modes.BUILD.viewMode = "CALCS" end,
	function() main.modes.BUILD.viewMode = "CONFIG" end,
	function() main.modes.BUILD.viewMode = "TREE" end,
	function()
		local life = main.modes.BUILD.calcsTab.mainOutput.Life
		check(life and life > 0, "the calculation gave no Life")
		report("life", life)
	end,
	function()
		if os.getenv("POB_MAC_TEST_SCREENSHOT") then TakeScreenshot() end
	end,
	function() finish(true) end,
}

local checked = false
local onSubFinished = launch.OnSubFinished
function launch:OnSubFinished(id, ...)
	local isUpdate = self.subScripts[id] and self.subScripts[id].type == "UPDATE"
	if isUpdate then
		checked = { ... }
	end
	return onSubFinished(self, id, ...)
end

local function updateStep()
	if not checked then return end
	local status, err = checked[1], checked[2]
	check(status, "update check failed: " .. tostring(err))
	if not reported("updatedFrom") then
		check(status == "normal", "expected an update to be offered, got " .. tostring(status))
		report("updatedFrom", launch.versionNumber)
		launch:ApplyUpdate(status)
	else
		check(status == "none", "a second update was offered right after updating")
		report("updatedTo", launch.versionNumber)
		finish(true)
	end
	checked = false
end

local frame, step = 0, 0
local onFrame = launch.OnFrame
function launch:OnFrame(...)
	onFrame(self, ...)
	if done then return end
	frame = frame + 1
	if self.promptMsg then
		return finish(false, "error screen: " .. StripEscapes(self.promptMsg))
	end
	if frame < 5 or not main or not main.modes then return end
	local err = PCall(function()
		if mode == "update" then
			updateStep()
		elseif mode == "newhost" then
			check(not checked, "the update check ran although it needs a newer app")
			local popup = main.popups[1]
			if popup and popup.title == "New App Version" then finish(true) end
		elseif frame % 5 == 0 then
			step = step + 1
			bootSteps[step]()
		end
	end)
	if err then finish(false, err) end
end
