param(
    [string]$TunnelName = "",
    [switch]$UseTailscaleFunnel,
    [string]$CorpusVersion = "v5"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Root "logs\public_deploy"
$BackupDir = Join-Path $Root "backups"
New-Item -ItemType Directory -Force -Path $LogDir, $BackupDir | Out-Null

# 1. Backup SQLite conversation DB if present
$ConvDb = Join-Path $Root "data\conversations.sqlite"
if (Test-Path $ConvDb) {
    $Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    Copy-Item $ConvDb (Join-Path $BackupDir "conversations_$Stamp.sqlite") -Force
}

# 2. Check Ollama readiness
try {
    $null = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
} catch {
    Write-Warning "Ollama is not responding on 127.0.0.1:11434. Starting ollama serve..."
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

# 3. Start production FastAPI (same-origin frontend/dist + public_mode=true + Corpus V5)
$env:VIETIRR_PUBLIC_MODE = "true"
$env:VIETIRR_CORPUS_VERSION = $CorpusVersion
$Py = Join-Path $Root ".venv_b2\Scripts\python.exe"
$ApiProc = Start-Process -FilePath $Py -ArgumentList "-m", "uvicorn", "viirr_api.app:app", "--host", "127.0.0.1", "--port", "8000" -WorkingDirectory $Root -RedirectStandardOutput (Join-Path $LogDir "uvicorn.out.log") -RedirectStandardError (Join-Path $LogDir "uvicorn.err.log") -PassThru -WindowStyle Hidden
$ApiProc.Id | Set-Content (Join-Path $LogDir "uvicorn.pid")

# 4. Start Public Tunnel (Tailscale Funnel or Cloudflare Tunnel)
if ($UseTailscaleFunnel) {
    tailscale funnel --bg 8000 | Out-Null
    Write-Output "Started FastAPI PID=$($ApiProc.Id) and Tailscale Funnel on https://desktop-j839hmi.tailbe0b4e.ts.net"
} else {
    $Cf = Join-Path $Root "tools\cloudflared.exe"
    if ($TunnelName) {
        $CfArgs = @("tunnel", "--no-autoupdate", "run", $TunnelName)
    } else {
        $CfArgs = @("tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:8000")
    }
    $CfProc = Start-Process -FilePath $Cf -ArgumentList $CfArgs -WorkingDirectory $Root -RedirectStandardOutput (Join-Path $LogDir "cloudflared.out.log") -RedirectStandardError (Join-Path $LogDir "cloudflared.err.log") -PassThru -WindowStyle Hidden
    $CfProc.Id | Set-Content (Join-Path $LogDir "cloudflared.pid")
    Write-Output "Started FastAPI PID=$($ApiProc.Id) and cloudflared PID=$($CfProc.Id). Check $LogDir\cloudflared.err.log for public URL."
}
