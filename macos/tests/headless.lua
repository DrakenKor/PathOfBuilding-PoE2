-- Boots PoB without a window on the shipped LuaJIT and C modules and opens a
-- build. cwd must be src/. HeadlessWrapper prints startup errors and then
-- returns normally, so success is asserted here.
local function abort(phase, msg)
	print("headless " .. phase .. " failed: " .. tostring(msg))
	os.exit(1)
end
local function phase(name, func)
	local ok, err = pcall(func)
	if not ok then abort(name, err) end
	if launch and launch.promptMsg then abort(name, launch.promptMsg) end
end
phase("startup", function() dofile("HeadlessWrapper.lua") end)
if not build then abort("startup", "no build mode") end
phase("new build", newBuild)
print("headless ok, version " .. tostring(launch.versionNumber))
