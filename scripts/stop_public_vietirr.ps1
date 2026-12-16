param(
    [switch]$DisableTailscaleFunnel
)
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Root "logs\public_deploy"
foreach ($name in @("cloudflared", "uvicorn")) {
    $pidFile = Join-Path $LogDir "$name.pid"
    if (Test-Path $pidFile) {
        $pidVal = Get-Content $pidFile | Select-Object -First 1
        if ($pidVal) { Stop-Process -Id ([int]$pidVal) -Force -ErrorAction SilentlyContinue }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    }
}
if ($DisableTailscaleFunnel) {
    tailscale funnel --https=443 off | Out-Null
}
Write-Output "Stopped VietIRR-RAG public server and tunnel."
