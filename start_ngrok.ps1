<#
    用 ngrok 把本機 MCP 服務開到 Internet（HTTPS + 固定網域）

    前置：
      1. 已安裝 ngrok 並設定 authtoken
         ngrok config add-authtoken <你的 token>
      2. MCP 服務已在 25565 執行（.\start_public_mcp.ps1）

    用法：
        .\start_ngrok.ps1                      # 前景執行，Ctrl+C 停止
        .\start_ngrok.ps1 -Background          # 背景執行
        .\start_ngrok.ps1 -Port 25565 -Domain xxx.ngrok-free.dev
#>
[CmdletBinding()]
param(
    [int]$Port = 25565,
    [string]$Domain = 'reverend-imprudent-available.ngrok-free.dev',
    [switch]$Background
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

# --- 找 ngrok（優先用官方最新版，winget 的 3.3.1 太舊會被伺服器拒絕）---
$candidates = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\ngrok\ngrok.exe'),
    (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\Ngrok.Ngrok_Microsoft.Winget.Source_8wekyb3d8bbwe\ngrok.exe')
)
$ngrok = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $ngrok) {
    $cmd = Get-Command ngrok -ErrorAction SilentlyContinue
    if ($cmd) { $ngrok = $cmd.Source }
}
if (-not $ngrok) {
    throw "找不到 ngrok.exe。請安裝：winget install Ngrok.Ngrok，或下載 https://ngrok.com/download"
}

$version = (& $ngrok version) -replace '^ngrok version\s*', ''
Write-Host "[ngrok] 版本：$version"

# --- 確認 authtoken 已設定 ---
$cfg = Join-Path $env:LOCALAPPDATA 'ngrok\ngrok.yml'
if (-not (Test-Path $cfg) -or -not (Select-String -Path $cfg -Pattern 'authtoken' -Quiet)) {
    throw "ngrok 尚未設定 authtoken。請先執行：& `"$ngrok`" config add-authtoken <token>（token 在 https://dashboard.ngrok.com/get-started/your-authtoken）"
}

# --- 確認 MCP 服務有在跑 ---
$listening = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if (-not $listening) {
    throw "本機 $Port 沒有服務在監聽。請先執行：.\start_public_mcp.ps1 -Background"
}

$publicUrl = "https://$Domain"
$tokenFile = Join-Path $here 'mcp_public_token.txt'
$token = ''
if (Test-Path $tokenFile) { $token = (Get-Content $tokenFile -Raw).Trim() }

Write-Host ""
Write-Host "  ngrok 通道" -ForegroundColor Cyan
Write-Host "  ----------------------------------------------"
Write-Host "  對外 URL    : $publicUrl/mcp"
Write-Host "  健康檢查    : $publicUrl/healthz"
Write-Host "  本機目標    : http://localhost:$Port"
Write-Host "  Inspector   : http://127.0.0.1:4040  （ngrok 即時請求記錄）"
Write-Host ""
if ($token) {
    Write-Host "  Client 設定（remote MCP）：" -ForegroundColor Cyan
    Write-Host @"
  {
    "mcp": {
      "servers": {
        "astrbot-pm-music": {
          "type": "remote",
          "url": "$publicUrl/mcp",
          "headers": {
            "Authorization": "Bearer $token",
            "ngrok-skip-browser-warning": "true"
          }
        }
      }
    }
  }
"@ -ForegroundColor DarkGray
}
Write-Host ""
Write-Host "  注意：免費方案用瀏覽器直接開 /healthz 會先看到 ngrok 警告頁，" -ForegroundColor Yellow
Write-Host "        MCP client 帶 JSON Accept 標頭不受影響。" -ForegroundColor Yellow
Write-Host ""

if ($Background) {
    $logDir = Join-Path $here 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $log = Join-Path $logDir 'ngrok.log'
    $proc = Start-Process -FilePath $ngrok -ArgumentList @('http', "$Port", '--domain', $Domain, '--log', 'stdout', '--log-format', 'logfmt') `
        -WorkingDirectory $here -RedirectStandardOutput $log -RedirectStandardError (Join-Path $logDir 'ngrok.err.log') `
        -WindowStyle Hidden -PassThru
    Start-Sleep -Seconds 6
    if ($proc.HasExited) {
        Write-Host "啟動失敗，請看 logs\ngrok.err.log" -ForegroundColor Red
        exit 1
    }
    Set-Content -Path (Join-Path $logDir 'ngrok.pid') -Value $proc.Id -Encoding ascii
    Write-Host "  [背景執行中] PID = $($proc.Id)，log = $log" -ForegroundColor Green
    Write-Host "  停止：Stop-Process -Id $($proc.Id)" -ForegroundColor DarkGray
}
else {
    & $ngrok http $Port --domain $Domain
}
