-- Entry point of the macOS app: runs the unmodified Launch.lua and makes the
-- update check aware of the native host.
--
-- PoB's updater replaces everything except the .app itself (engine, LuaJIT and
-- C modules). macos/host/VERSION is raised whenever those change. The check
-- below compares it with the host that is running before updating, because a Lua
-- tree made for a newer host may not start on this one; when it is newer, the
-- user is sent to the download page instead.
--
-- The launcher copies this file from the bundle at every start. It is not in the
-- update manifest.

dofile("Launch.lua")

local RELEASES = "https://github.com/DrakenKor/PathOfBuilding-PoE2/releases/latest"
local hostVersion = tonumber(os.getenv("POB_MAC_HOST_VERSION"))

-- The updater's own source, so that beta users are compared with the beta tree.
local function hostVersionURL()
	local doc = require("xml").LoadXMLFile("manifest.xml")
	local branch, url
	for _, node in ipairs(doc and doc[1] or { }) do
		if type(node) == "table" and node.elem == "Version" then
			branch = node.attrib.branch
		elseif type(node) == "table" and node.elem == "Source" and node.attrib.part == "default" then
			url = node.attrib.url
		end
	end
	return branch and url and url:gsub("{branch}", branch) .. "macos/host/VERSION"
end

local function offerDownload()
	main:OpenConfirmPopup("New App Version",
		"This update needs a newer version of the Mac app.\n\nDownload it, then drag it to Applications.\nYour builds and settings are kept.",
		"Download", function() OpenURL(RELEASES) end)
end

local checkForUpdate = launch.CheckForUpdate
local offered = false
function launch:CheckForUpdate(inBackground)
	if self.updateCheckRunning then
		return
	end
	local url = hostVersionURL()
	if not (url and hostVersion) then
		return checkForUpdate(self, inBackground)
	end
	self.updateCheckRunning = true
	self.updateProgress = "Checking..."
	self.lastUpdateCheck = GetTime()
	self:DownloadPage(url, function(response, errMsg)
		self.updateCheckRunning = false
		local wanted = not errMsg and tonumber(response.body)
		if wanted and wanted > hostVersion then
			ConPrintf("Update needs host %d, this is host %d", wanted, hostVersion)
			if main and not (inBackground and offered) then
				offered = true
				offerDownload()
			end
			return
		end
		checkForUpdate(self, inBackground)
	end)
end

-- macos/tool.py test
local test = os.getenv("POB_MAC_TEST")
if test then
	dofile(test)
end
