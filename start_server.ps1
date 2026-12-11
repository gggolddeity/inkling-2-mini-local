# Windows wrapper around serve.py (which holds the actual logic and works on any OS).
#   .\start_server.ps1                      chat:  16k context
#   .\start_server.ps1 -Mode agent          agent: 64k context, 4-bit KV cache (for agent harnesses)
#   .\start_server.ps1 -Mode long           long:  131k context
#   .\start_server.ps1 -Lan                 also listen on the LAN address, API key required (api_key.txt)
#   .\start_server.ps1 -Original            unpatched upstream weights
#   .\start_server.ps1 -Mode agent -Lan -Ctx 32768   agent mode with a smaller context (fits a busy 6 GB card)
# Web UI and OpenAI-compatible API: http://127.0.0.1:8090
param(
    [ValidateSet("chat", "agent", "long")][string]$Mode = "chat",
    [switch]$LongContext,             # kept for compatibility: same as -Mode long
    [switch]$Original,
    [switch]$Lan,
    [string]$LanIp = "",
    [int]$Port = 8090,
    [int]$Ctx = 0,                     # override the context size of the mode, e.g. 32768
    [string]$Effort = "low",
    [int]$ReasoningBudget = 1024
)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($LongContext) { $Mode = "long" }
$pyArgs = @((Join-Path $root "serve.py"), "--mode", $Mode, "--port", $Port, "--effort", $Effort,
            "--reasoning-budget", $ReasoningBudget)
if ($Ctx -gt 0) { $pyArgs += @("--ctx", $Ctx) }
if ($Original) { $pyArgs += "--original" }
if ($Lan) {
    if (-not $LanIp) {
        # the physical adapter that owns the default gateway (VPN / tunnel adapters are skipped)
        $physical = (Get-NetAdapter -Physical | Where-Object Status -eq "Up").ifIndex
        $LanIp = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $physical -contains $_.InterfaceIndex } |
            Select-Object -First 1).IPv4Address.IPAddress
    }
    $pyArgs += "--lan"
    if ($LanIp) { $pyArgs += @("--lan-ip", $LanIp) }
}
& python @pyArgs
