-- Compiles every Lua file named on stdin with the shipped LuaJIT. Most classes
-- load on first use, so starting the app would not find a syntax error in them.
local count, failed = 0, 0
for path in io.lines() do
	count = count + 1
	local ok, err = loadfile(path)
	if not ok then
		failed = failed + 1
		print(err)
	end
end
print(("%d files, %d do not compile"):format(count, failed))
os.exit(failed == 0 and count > 0 and 0 or 1)
