-- LocalScript named ElsewhereSpectator in StarterPlayer > StarterPlayerScripts.
-- Read-only local camera/UI. No HttpService, Remotes, credentials or server controls.
local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local UserInputService = game:GetService("UserInputService")
local player = Players.LocalPlayer
local AUTO_START = false -- opt-in visitors; set true only on a dedicated broadcast place
local ANGULAR_SPEED = 0.06
local active, angle = false, 0
local center, radius = Vector3.new(0, 5, 0), 70
local targetCenter, targetRadius = center, radius
local previousCamera, previousType, previousSubject, previousCFrame, previousFocus
local gui = Instance.new("ScreenGui")
gui.Name = "ElsewhereSpectator"
gui.ResetOnSpawn = false
gui.Parent = player:WaitForChild("PlayerGui")
local button = Instance.new("TextButton")
button.Size = UDim2.fromOffset(320, 44)
button.Position = UDim2.fromOffset(16, 16)
button.BackgroundColor3 = Color3.fromRGB(22, 25, 35)
button.TextColor3 = Color3.fromRGB(235, 240, 250)
button.TextSize = 16
button.Text = "Spectate [V]"
button.Parent = gui

local function releaseCamera()
    if previousCamera and previousCamera.Parent then
        previousCamera.CameraType = previousType
        if previousSubject and previousSubject.Parent then
            previousCamera.CameraSubject = previousSubject
        else
            local character = player.Character
            local humanoid = character and character:FindFirstChildOfClass("Humanoid")
            if humanoid then previousCamera.CameraSubject = humanoid end
        end
        previousCamera.CFrame = previousCFrame
        previousCamera.Focus = previousFocus
    end
    previousCamera = nil
end

local function captureCamera(camera)
    releaseCamera()
    previousCamera = camera
    previousType, previousSubject = camera.CameraType, camera.CameraSubject
    previousCFrame, previousFocus = camera.CFrame, camera.Focus
    camera.CameraType = Enum.CameraType.Scriptable
end

local function toggle()
    active = not active
    if not active then releaseCamera() end
end
local clickConnection = button.Activated:Connect(toggle)
local keyConnection = UserInputService.InputBegan:Connect(function(input, processed)
    if not processed and not UserInputService:GetFocusedTextBox()
        and input.KeyCode == Enum.KeyCode.V then toggle() end
end)

-- Recompute bounds once a second, not once per rendered frame. Streaming may expose
-- only part of a world; disable Workspace.StreamingEnabled for the small capture place.
local elapsed = 1
local function updateBoundsAndLabel()
    local root = workspace:FindFirstChild("ElsewhereWorld")
    local model = root and root:FindFirstChild("Snapshot")
    if model and model:IsA("Model") and #model:GetChildren() > 0 then
        local bounds, size = model:GetBoundingBox()
        targetCenter = bounds.Position
        local camera = workspace.CurrentCamera
        local viewport = camera and camera.ViewportSize
        local aspect = viewport and math.max(0.25, viewport.X / math.max(1, viewport.Y)) or 1
        local vertical = math.rad(camera and camera.FieldOfView or 70) / 2
        local halfAngle = math.min(vertical, math.atan(math.tan(vertical) * aspect))
        targetRadius = math.max(45, (size.Magnitude / 2) / math.sin(halfAngle) * 1.15)
    else
        targetCenter, targetRadius = Vector3.new(0, 5, 0), 70
    end
    local status = root and root:GetAttribute("BridgeStatus") or "waiting"
    local last = root and root:GetAttribute("LastSuccessUnix")
    if status == "ok" and type(last) == "number" and os.time() - last > 30 then status = "stale" end
    button.Text = (active and "Exit spectator [V]" or "Spectate [V]") .. " | " .. tostring(status)
end

local binding = "ElsewhereSpectatorCamera"
RunService:BindToRenderStep(binding, Enum.RenderPriority.Camera.Value + 1, function(dt)
    elapsed = elapsed + dt
    if elapsed >= 1 then elapsed = 0; updateBoundsAndLabel() end
    if not active then return end
    local camera = workspace.CurrentCamera
    if not camera then return end
    if camera ~= previousCamera then captureCamera(camera) end
    -- Reassert after respawn/default camera scripts. Never changes server physics.
    camera.CameraType = Enum.CameraType.Scriptable
    local blend = 1 - math.exp(-math.min(dt, 0.2) * 2)
    center = center:Lerp(targetCenter, blend)
    radius = radius + (targetRadius - radius) * blend
    angle = (angle + math.min(dt, 0.2) * ANGULAR_SPEED) % (2 * math.pi)
    local offset = Vector3.new(math.cos(angle), 0.55, math.sin(angle)).Unit * radius
    camera.CFrame = CFrame.lookAt(center + offset, center)
    camera.Focus = CFrame.new(center)
end)
active = AUTO_START
script.Destroying:Connect(function()
    RunService:UnbindFromRenderStep(binding)
    clickConnection:Disconnect()
    keyConnection:Disconnect()
    releaseCamera()
    gui:Destroy()
end)
