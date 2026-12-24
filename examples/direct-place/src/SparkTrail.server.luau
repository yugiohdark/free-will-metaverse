-- Synthetic, operator-authored demonstration. No owner context or external services.
-- This script runs in Roblox, NOT in the local Rojo build process.
local Players = game:GetService("Players")
local StarterGui = game:GetService("StarterGui")

local instructions = StarterGui:WaitForChild("DemoLabel"):WaitForChild("Instructions")
instructions.Size = UDim2.new(1, -24, 0, 64)
instructions.Position = UDim2.new(0, 12, 0, 12)
instructions.TextColor3 = Color3.fromRGB(240, 250, 255)
instructions.BackgroundColor3 = Color3.fromRGB(20, 32, 44)

local function addPlayer(player: Player)
    if player:FindFirstChild("leaderstats") then
        return
    end
    local stats = Instance.new("Folder")
    stats.Name = "leaderstats"
    local sparks = Instance.new("IntValue")
    sparks.Name = "Sparks"
    sparks.Parent = stats
    local laps = Instance.new("IntValue")
    laps.Name = "Laps"
    laps.Parent = stats
    stats.Parent = player
end

Players.PlayerAdded:Connect(addPlayer)
for _, player in Players:GetPlayers() do
    addPlayer(player)
end

local trail = Instance.new("Folder")
trail.Name = "SyntheticSparkTrail"
trail.Parent = workspace
local positions = {
    Vector3.new(15, 3, 0),
    Vector3.new(8, 3, 16),
    Vector3.new(-12, 3, 12),
    Vector3.new(-16, 3, -8),
    Vector3.new(6, 3, -17),
}

for index, position in positions do
    local orb = Instance.new("Part")
    orb.Name = "DemoSpark" .. index
    orb.Shape = Enum.PartType.Ball
    orb.Material = Enum.Material.Neon
    orb.Color = Color3.fromHSV(index / #positions, 0.65, 1)
    orb.Size = Vector3.new(3, 3, 3)
    orb.Position = position
    orb.Anchored = true
    orb.CanCollide = false
    orb.Parent = trail
    local available = true

    orb.Touched:Connect(function(hit: BasePart)
        if not available then
            return
        end
        local character = hit:FindFirstAncestorOfClass("Model")
        local player = character and Players:GetPlayerFromCharacter(character)
        local humanoid = character and character:FindFirstChildOfClass("Humanoid")
        if not player or not humanoid or humanoid.Health <= 0 then
            return
        end
        local stats = player:FindFirstChild("leaderstats")
        if not stats then
            return
        end
        -- Shared orb cooldown prevents repeated limb touches granting many points.
        available = false
        orb.Transparency = 0.8
        stats.Sparks.Value += 1
        if stats.Sparks.Value >= 5 then
            stats.Sparks.Value = 0
            stats.Laps.Value += 1
        end
        task.delay(4, function()
            if orb.Parent then
                orb.Transparency = 0
                available = true
            end
        end)
    end)
end

print("Synthetic Spark Trail ready: local play only; no persistence, purchases, or network APIs.")
