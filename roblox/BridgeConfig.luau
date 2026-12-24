-- ModuleScript named BridgeConfig, child of ElsewhereBridge in ServerScriptService.
-- This entire module MUST remain server-only. Never put it in ReplicatedStorage.
return {
    BaseUrl = "https://YOUR-HARNESS.example", -- HTTPS origin only, no trailing slash/path
    WorldId = "elsewhere",
    PollSeconds = 5, -- per Roblox server; multiple servers multiply upstream traffic
    AuthMode = "secret", -- secret (recommended), server-config (fallback), or none
    SecretName = "ELSEWHERE_READ_TOKEN", -- store the raw token, without 'Bearer '
    -- Fallback ONLY when Secrets/Local Secrets are unavailable. Set AuthMode explicitly.
    -- Paste only into your private Studio server ModuleScript, never this repository/chat.
    ServerOnlyReadToken = "",
}
