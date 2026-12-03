<#
    啟動對外的 MCP 服務（Streamable HTTP + Bearer token）

    用法：
        .\start_public_mcp.ps1                 # 前景執行，Ctrl+C 停止（預設 port 25565）
        .\start_public_mcp.ps1 -Port 25566     # 換 port
        .\start_public_mcp.ps1 -Background     # 背景執行，log 寫到 logs\public_mcp.log
        .\start_public_mcp.ps1 -RotateToken    # 重新產生一組 token（舊的立即失效）

    Token 存放於 mcp_public_token.txt，請當成密碼保管，不要上傳到 Git。
#>
[CmdletBinding()]
param(
    [int]$Port = 25565,
    [switch]$Background,
    [switch]$RotateToken
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$python = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "找不到 $python，請先建立虛擬環境（python -m venv .venv）。"
}

$tokenFile = Join-Path $here 'mcp_public_token.txt'
if ($RotateToken -or -not (Test-Path $tokenFile)) {
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
    Set-Content -Path $tokenFile -Value $token -Encoding ascii -NoNewline
    Write-Host "[MCP] 已產生新的存取 token -> $tokenFile" -ForegroundColor Yellow
}
else {
    $token = (Get-Content $tokenFile -Raw).Trim()
}

$env:MCP_HOST = '0.0.0.0'
$env:MCP_PORT = "$Port"
$env:MCP_AUTH_TOKEN = $token

$lanIp = '127.0.0.1'
try {
    $lanIp = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
        Sort-Object InterfaceMetric |
        Select-Object -First 1 -ExpandProperty IPAddress)
}
catch { }

Write-Host ""
Write-Host "  對外 MCP 服務" -ForegroundColor Cyan
Write-Host "  ----------------------------------------------"
Write-Host "  Port        : $Port"
Write-Host "  區網 URL    : http://${lanIp}:$Port/mcp"
Write-Host "  對外 URL    : http://<公網IP或DDNS>:$Port/mcp"
Write-Host "  健康檢查    : http://<公網IP或DDNS>:$Port/healthz"
Write-Host "  Token 檔    : $tokenFile"
Write-Host ""
Write-Host "  OpenCode / 客戶端設定（remote MCP）：" -ForegroundColor Cyan
$snippet = @"
  {
    "mcp": {
      "servers": {
        "astrbot-pm-music": {
          "type": "remote",
          "url": "http://<公網IP或DDNS>:$Port/mcp",
          "headers": { "Authorization": "Bearer $token" }
        }
      }
    }
  }
"@
Write-Host $snippet -ForegroundColor DarkGray
Write-Host ""

if ($Background) {
    $logDir = Join-Path $here 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $log = Join-Path $logDir 'public_mcp.log'
    $proc = Start-Process -FilePath $python -ArgumentList 'mcp_server.py' -WorkingDirectory $here `
        -RedirectStandardOutput $log -RedirectStandardError (Join-Path $logDir 'public_mcp.err.log') `
        -WindowStyle Hidden -PassThru
    Start-Sleep -Seconds 3
    if ($proc.HasExited) {
        Write-Host "啟動失敗，請看 logs\public_mcp.err.log" -ForegroundColor Red
        exit 1
    }
    Set-Content -Path (Join-Path $logDir 'public_mcp.pid') -Value $proc.Id -Encoding ascii
    Write-Host "  [背景執行中] PID = $($proc.Id)，log = $log" -ForegroundColor Green
    Write-Host "  停止：Stop-Process -Id $($proc.Id)" -ForegroundColor DarkGray
}
else {
    & $python mcp_server.py
}
