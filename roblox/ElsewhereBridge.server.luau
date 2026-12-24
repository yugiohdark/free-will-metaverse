-- Script named ElsewhereBridge in ServerScriptService. RunContext = Server.
-- Children: BridgeConfig and SnapshotReconciler (both ModuleScripts).
local HttpService = game:GetService("HttpService")
local ServerScriptService = game:GetService("ServerScriptService")
assert(script:IsDescendantOf(ServerScriptService), "Bridge must remain server-only")
local Config = require(script:WaitForChild("BridgeConfig", 10))
local Reconciler = require(script:WaitForChild("SnapshotReconciler", 10))
assert(type(Config.BaseUrl) == "string"
    and Config.BaseUrl:match("^https://[a-zA-Z0-9%.%-]+$")
    and not Config.BaseUrl:find("YOUR%-HARNESS"), "Configure a trusted HTTPS origin")
assert(Reconciler.isSlug(Config.WorldId), "Invalid configured world slug")
assert(type(Config.PollSeconds) == "number" and Config.PollSeconds >= 2
    and Config.PollSeconds <= 120, "PollSeconds must be 2..120")
assert(Config.AuthMode == "secret" or Config.AuthMode == "server-config"
    or Config.AuthMode == "none", "Choose an explicit authentication mode")
assert(HttpService.HttpEnabled, "Enable Allow HTTP Requests in Experience Settings")
if Config.AuthMode == "secret" then
    assert(type(Config.SecretName) == "string" and #Config.SecretName > 0,
        "Configure SecretName")
elseif Config.AuthMode == "server-config" then
    assert(type(Config.ServerOnlyReadToken) == "string" and #Config.ServerOnlyReadToken > 0
        and not Config.ServerOnlyReadToken:find("[\r\n]"), "Configure server-only read token")
end

-- Never adopt or delete an existing folder: a duplicate installation must fail safely.
-- Keep all scenery, SpawnLocations, and other scripts OUTSIDE this dedicated folder.
assert(not workspace:FindFirstChild("ElsewhereWorld"), "Duplicate bridge root; stop test or remove duplicate Script")
local root = Instance.new("Folder")
root.Name = "ElsewhereWorld"
root:SetAttribute("WorldId", Config.WorldId)
root:SetAttribute("BridgeStatus", "starting")
root:SetAttribute("Revision", -1)
root.Parent = workspace
local state = Reconciler.new(root, Config.WorldId)
local url = Config.BaseUrl .. "/v1/worlds/" .. Config.WorldId .. "/snapshot"
local alive, failures = true, 0
script.Destroying:Connect(function() alive = false end)
game:BindToClose(function() alive = false end)

local function poll()
    -- Retrieve again each poll so secret rotation takes effect. Never tostring(), print,
    -- send to clients, put in URLs, or log errors that could contain credentials.
    local headers = {Accept="application/json"}
    if Config.AuthMode == "secret" then
        local ok, secret = pcall(function()
            return HttpService:GetSecret(Config.SecretName):AddPrefix("Bearer ")
        end)
        if not ok then return false, "auth-configuration" end
        headers.Authorization = secret
    elseif Config.AuthMode == "server-config" then
        headers.Authorization = "Bearer " .. Config.ServerOnlyReadToken
    end
    local ok, body = pcall(function()
        return HttpService:GetAsync(url, true, headers)
    end)
    if not ok then return false, "http" end
    if not alive or root.Parent ~= workspace then return false, "stopped" end
    if type(body) ~= "string" or #body > Reconciler.MAX_BODY_BYTES then
        return false, "body-limit"
    end
    local decoded, snapshot = pcall(function() return HttpService:JSONDecode(body) end)
    if not decoded then return false, "json" end
    return state:apply(snapshot)
end

while alive and root.Parent == workspace do
    -- Sequential requests, never one new coroutine per timer tick. Roblox owns the HTTP
    -- timeout; a hung call does not spawn overlapping requests. Retry has capped jitter.
    local safe, success, code = pcall(poll)
    if not alive or root.Parent ~= workspace then break end
    if safe and success then
        failures = 0
        root:SetAttribute("BridgeStatus", "ok")
        root:SetAttribute("LastSuccessUnix", os.time())
    else
        failures = math.min(failures + 1, 8)
        root:SetAttribute("BridgeStatus", "retrying")
        -- Only static local reason codes, never provider error/body/URL/header strings.
        local reason = safe and code or "internal"
        if failures == 1 or failures == 4 then
            warn("Elsewhere bridge retrying (" .. tostring(reason) .. "); last good scene retained")
        end
    end
    local delay = math.min(120, Config.PollSeconds * 2 ^ math.min(failures, 5))
    task.wait(math.min(120, delay * (0.9 + math.random() * 0.2)))
end
