-- Server-only ModuleScript, child of ElsewhereBridge. No network or executable payloads.
-- Plain Lua-compatible syntax permits offline logic tests; Roblox supplies engine APIs.
local Reconciler = {}
Reconciler.MAX_PARTS = 1000
Reconciler.MAX_BODY_BYTES = 2 * 1024 * 1024
local MATERIALS = {Wood=true, Slate=true, Glass=true, Neon=true, Grass=true,
    Sand=true, SmoothPlastic=true}
local SHAPES = {Block=true, Ball=true, Cylinder=true}

local function finite(value, minimum, maximum)
    return type(value) == "number" and value == value
        and value >= minimum and value <= maximum
end

local function slug(value)
    return type(value) == "string" and #value >= 1 and #value <= 64
        and value:match("^[a-z0-9][a-z0-9_-]*$") ~= nil
end
Reconciler.isSlug = slug

local function arrayLength(value, maximum)
    if type(value) ~= "table" then return nil end
    local count = 0
    for key in pairs(value) do
        if not finite(key, 1, maximum) or key % 1 ~= 0 then return nil end
        count = count + 1
        if count > maximum then return nil end
    end
    for index = 1, count do
        if value[index] == nil then return nil end
    end
    return count
end

local function vector(value, minimum, maximum, integer)
    if arrayLength(value, 3) ~= 3 then return false end
    for index = 1, 3 do
        if not finite(value[index], minimum, maximum)
            or (integer and value[index] % 1 ~= 0) then return false end
    end
    return true
end

-- Validate every field before creating/destroying anything. Discard unknown fields;
-- incoming strings can never select arbitrary Instance classes, properties or code.
function Reconciler.validate(snapshot, worldId)
    if type(snapshot) ~= "table" or snapshot.world_id ~= worldId
        or not slug(worldId) then return nil, "world" end
    if not finite(snapshot.revision, 0, 9007199254740991)
        or snapshot.revision % 1 ~= 0 then return nil, "revision" end
    local count = arrayLength(snapshot.parts, Reconciler.MAX_PARTS)
    if count == nil then return nil, "parts" end
    local seen, normalized = {}, {}
    for index = 1, count do
        local part = snapshot.parts[index]
        if type(part) ~= "table" or not slug(part.id) or not slug(part.owner)
            or seen[part.id] then return nil, "identity" end
        if not vector(part.position, -10000, 10000, false)
            or not vector(part.size, 0.05, 512, false)
            or not vector(part.color, 0, 255, true) then return nil, "geometry" end
        if type(part.material) ~= "string" or not MATERIALS[part.material]
            or type(part.shape) ~= "string" or not SHAPES[part.shape] then
            return nil, "appearance"
        end
        seen[part.id] = true
        normalized[index] = {
            id=part.id, owner=part.owner,
            position={part.position[1], part.position[2], part.position[3]},
            size={part.size[1], part.size[2], part.size[3]},
            color={part.color[1], part.color[2], part.color[3]},
            material=part.material, shape=part.shape,
        }
    end
    return {world_id=worldId, revision=snapshot.revision, parts=normalized}
end

function Reconciler.new(folder, worldId)
    assert(folder:IsA("Folder") and slug(worldId), "Invalid bridge root")
    local self = {revision=-1, current=nil}

    function self:apply(raw)
        local snapshot, reason = Reconciler.validate(raw, worldId)
        if not snapshot then return false, reason end
        if snapshot.revision < self.revision then return false, "stale" end
        if snapshot.revision == self.revision and self.current
            and self.current.Parent == folder then return true, "unchanged" end

        -- Build a full replacement OFF Workspace. Invalid payloads or build errors
        -- preserve the last good scene; no partial deletions from invalid snapshots.
        -- Commit has no yielding calls. Replacement also reconciles removals and owners.
        local staged = Instance.new("Model")
        staged.Name = "Snapshot"
        local built = pcall(function()
            for _, item in ipairs(snapshot.parts) do
                local part = Instance.new("Part")
                part.Parent = staged -- ensures cleanup even if a later property fails
                part.Name = item.id
                part:SetAttribute("ElsewhereOwner", item.owner)
                part.Anchored = true
                part.CanCollide = false -- display geometry cannot trap visitors
                part.CanTouch = false
                part.CanQuery = false
                part.CastShadow = true
                part.Size = Vector3.new(item.size[1], item.size[2], item.size[3])
                part.Position = Vector3.new(item.position[1], item.position[2], item.position[3])
                part.Color = Color3.fromRGB(item.color[1], item.color[2], item.color[3])
                part.Material = Enum.Material[item.material]
                part.Shape = Enum.PartType[item.shape]
            end
        end)
        if not built then
            staged:Destroy()
            return false, "build"
        end
        local old = self.current
        staged.Parent = folder
        self.current = staged
        self.revision = snapshot.revision
        if old then old:Destroy() end
        folder:SetAttribute("Revision", snapshot.revision)
        folder:SetAttribute("PartCount", #snapshot.parts)
        return true, "applied"
    end
    return self
end

return Reconciler
