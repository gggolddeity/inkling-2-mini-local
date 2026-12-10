# Windows Firewall rule for remote access to llama-server through WireGuard on the MikroTik.
# Run elevated. Allows inbound TCP to llama-server.exe ONLY from the router and the WireGuard subnet.
#   .\setup_firewall.ps1            create / refresh the rule
#   .\setup_firewall.ps1 -Remove    delete it
param(
    [int]$Port = 8090,
    [string]$Router = "",                     # router LAN address (source of masqueraded WireGuard traffic);
                                              # default: the default gateway of the physical network adapter
    [string]$WgSubnet = "10.77.0.0/24",       # WireGuard subnet (used if the router does not masquerade)
    [switch]$Remove
)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Router) {
    $physical = (Get-NetAdapter -Physical | Where-Object Status -eq "Up").ifIndex
    $Router = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $physical -contains $_.InterfaceIndex } |
        Select-Object -First 1).IPv4DefaultGateway.NextHop
}
$exe = Join-Path $root "runtime\llama-b12835\llama-server.exe"
$name = "Inkling llama-server (WireGuard via MikroTik)"
$log = Join-Path $root "results\setup_firewall.log"

try {
    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if ($Remove) {
        "removed" | Out-File $log -Encoding utf8
    } else {
        New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
            -Program $exe -RemoteAddress $Router, $WgSubnet -Profile Any -ErrorAction Stop | Out-Null
        Get-NetFirewallRule -DisplayName $name | ForEach-Object {
            $a = $_ | Get-NetFirewallAddressFilter; $p = $_ | Get-NetFirewallPortFilter
            "OK: '$($_.DisplayName)' enabled=$($_.Enabled) action=$($_.Action) profile=$($_.Profile) port=$($p.LocalPort) remote=$($a.RemoteAddress -join ',')"
        } | Out-File $log -Encoding utf8
    }
} catch {
    "ERROR: $_" | Out-File $log -Encoding utf8
}
