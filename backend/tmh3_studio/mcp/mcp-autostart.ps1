# Tela MCP 桥接开机自启：先检测 17861，未监听才拉起，避免与计划任务重复启动冲突。
# 参数 $PyExe：pythonw.exe 绝对路径，由中台后端写入 Run 项时传入。
param([string]$PyExe = '')
$ErrorActionPreference = 'SilentlyContinue'
# 脚本与 bridge.py 同在 backend\tmh3_studio\mcp\ 下（2.0 目录结构）
$Script = Join-Path $PSScriptRoot 'bridge.py'
$Root = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
if (-not (Test-Path $Script)) { exit 0 }

$listening = $false
try { $listening = [bool](Get-NetTCPConnection -LocalPort 17861 -State Listen -ErrorAction SilentlyContinue) } catch {}
if (-not $listening) {
    try { $listening = [bool](netstat -ano | Select-String ':17861\s+.*LISTENING') } catch {}
}
if ($listening) { exit 0 }

if (-not $PyExe -or -not (Test-Path $PyExe)) { $PyExe = 'pythonw.exe' }
Start-Process -FilePath $PyExe -ArgumentList "`"$Script`" --port 17861" -WorkingDirectory $Root -WindowStyle Hidden
