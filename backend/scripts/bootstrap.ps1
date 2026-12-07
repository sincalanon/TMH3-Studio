# TMH3 Studio v2.0 全环境自适应启动引导引擎 (UTF-8 with BOM)
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# 脚本位于 <根>/backend/scripts/，根目录为上两级
$RootDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location -Path $RootDir
$Host.UI.RawUI.WindowTitle = "TMH3 Studio · 清爽全自动启动与创作中台 v2.0"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  TMH3 Studio · MiniMax-H3 清爽全自动创作中台 v2.0" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

function Test-WorkingPython([string]$ExePath) {
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return $false }
    if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { return $false }
    try {
        $out = & $ExePath -c "import sys; print('PY_OK' if sys.version_info >= (3, 9) else 'OLD')" 2>$null
        return ($LASTEXITCODE -eq 0 -and ($out -join "") -match "PY_OK")
    } catch {
        return $false
    }
}

function Find-SystemPython {
    # 1. 优先检查自带绿色版 python_embeded
    $localEmbed = Join-Path $RootDir "python_embeded\python.exe"
    if (Test-WorkingPython $localEmbed) { return $localEmbed }

    # 2. 检查 Windows 官方 Python 启动器 py.exe (即使安装时未勾选 Add to PATH 也能精准找到!)
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        try {
            $pyResolved = (& $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
            if ($pyResolved) { $pyResolved = $pyResolved.Trim() }
            if (Test-WorkingPython $pyResolved) { return $pyResolved }
        } catch {}
    }

    # 3. 检查当前 PATH 中的 python / python3 (实测运行，兼容微软商店安装的真实 Python，同时自动跳过 0KB 假别名!)
    foreach ($cmdName in @("python.exe", "python3.exe")) {
        $cmds = Get-Command $cmdName -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if (Test-WorkingPython $c.Source) { return $c.Source }
        }
    }

    # 4. 扫描 Windows 注册表 PythonCore (覆盖 HKCU 与 HKLM)
    $regRoots = @(
        "HKCU:\Software\Python\PythonCore",
        "HKLM:\Software\Python\PythonCore",
        "HKLM:\Software\WOW6432Node\Python\PythonCore"
    )
    foreach ($rr in $regRoots) {
        if (Test-Path $rr) {
            $vers = Get-ChildItem -Path $rr -ErrorAction SilentlyContinue | Sort-Object Name -Descending
            foreach ($v in $vers) {
                $ip = Join-Path $v.PSPath "InstallPath"
                if (Test-Path $ip) {
                    $prop = Get-ItemProperty -Path $ip -ErrorAction SilentlyContinue
                    if ($prop.ExecutablePath -and (Test-WorkingPython $prop.ExecutablePath)) {
                        return $prop.ExecutablePath
                    }
                    if ($prop.'(default)') {
                        $cand = Join-Path $prop.'(default)' "python.exe"
                        if (Test-WorkingPython $cand) { return $cand }
                    }
                }
            }
        }
    }

    # 5. 扫描 C:\Users\* 所有账户目录 (彻底解决右键“以管理员身份运行”导致环境变量切换到 Administrator 找不到原账户 Python 的问题!)
    $cands = New-Object System.Collections.Generic.List[string]
    if (Test-Path "C:\Users") {
        foreach ($uDir in (Get-ChildItem "C:\Users" -Directory -ErrorAction SilentlyContinue)) {
            $u = $uDir.FullName
            foreach ($p in (Get-ChildItem "$u\AppData\Local\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
                $cands.Add($p.FullName)
            }
            $cands.Add("$u\anaconda3\python.exe")
            $cands.Add("$u\miniconda3\python.exe")
            $cands.Add("$u\scoop\apps\python\current\python.exe")
        }
    }

    # 6. 扫描全盘常见安装位置与 ComfyUI 便携包目录
    foreach ($p in (Get-ChildItem "C:\Program Files\Python3*\python.exe", "C:\Python3*\python.exe", "C:\ProgramData\anaconda3\python.exe", "C:\ProgramData\miniconda3\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
        $cands.Add($p.FullName)
    }
    $parentDir = Split-Path -Parent $RootDir
    if ($parentDir) {
        $cands.Add((Join-Path $parentDir "ComfyUI_windows_portable\python_embeded\python.exe"))
    }
    foreach ($drv in @("C", "D", "E", "F")) {
        if (Test-Path "${drv}:\AIGC\ComfyUI_windows_portable\python_embeded\python.exe") {
            $cands.Add("${drv}:\AIGC\ComfyUI_windows_portable\python_embeded\python.exe")
        }
    }

    foreach ($cand in $cands) {
        if (Test-WorkingPython $cand) { return $cand }
    }
    return ""
}

function Install-PortablePython {
    Write-Host ""
    Write-Host "[自动配置] 未找到现成 Python 3.9+，正在从国内华为云镜像自动拉取 11MB 官方绿色免安装版 Python 3.12..." -ForegroundColor Yellow
    $PyDir = Join-Path $RootDir "python_embeded"
    New-Item -ItemType Directory -Force -Path $PyDir | Out-Null
    $PyZip = Join-Path $env:TEMP "tela_python312_embed.zip"

    $urls = @(
        "https://mirrors.huaweicloud.com/python/3.12.8/python-3.12.8-embed-amd64.zip",
        "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip"
    )
    $dlOk = $false
    foreach ($u in $urls) {
        try {
            Write-Host "  -> 下载源: $u"
            Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $PyZip -TimeoutSec 60
            if ((Test-Path $PyZip) -and ((Get-Item $PyZip).Length -gt 5000000)) {
                $dlOk = $true
                break
            }
        } catch {
            Write-Host "  -> 切换备用源..." -ForegroundColor DarkYellow
        }
    }
    if (-not $dlOk) {
        Write-Host "[错误] 自动下载绿色版 Python 失败，请检查网络连接！" -ForegroundColor Red
        exit 1
    }

    Expand-Archive -Path $PyZip -DestinationPath $PyDir -Force
    $PthFile = Join-Path $PyDir "python312._pth"
    "python312.zip`r`n.`r`n..`r`nLib\site-packages`r`nimport site`r`n" | Set-Content -Path $PthFile -Encoding ASCII

    $PyExe = Join-Path $PyDir "python.exe"
    $GetPip = Join-Path $env:TEMP "tela_get_pip.py"
    Write-Host "[自动配置] 正在初始化 pip 包管理器..." -ForegroundColor Yellow
    Invoke-WebRequest -UseBasicParsing -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $GetPip -TimeoutSec 60
    & $PyExe $GetPip -i https://pypi.tuna.tsinghua.edu.cn/simple --no-warn-script-location
    return $PyExe
}

$PyExe = Find-SystemPython
if ([string]::IsNullOrWhiteSpace($PyExe)) {
    $PyExe = Install-PortablePython
}

Write-Host "[1/2] 已就绪 Python 环境: $PyExe" -ForegroundColor Green

# 检查 pip 是否存在（兼容极少数未装 pip 的精简 Python）
& $PyExe -c "import fastapi, uvicorn, multipart, requests" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $PyExe -m pip --version >$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[1/2] 检测到当前 Python 缺少 pip，正在自动补齐..." -ForegroundColor Yellow
        & $PyExe -m ensurepip --upgrade 2>$null
        if ($LASTEXITCODE -ne 0) {
            $GetPip = Join-Path $env:TEMP "tela_get_pip.py"
            Invoke-WebRequest -UseBasicParsing -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $GetPip -TimeoutSec 60
            & $PyExe $GetPip -i https://pypi.tuna.tsinghua.edu.cn/simple
        }
    }

    Write-Host "[1/2] 首次运行正在通过国内清华镜像安装超轻量界面组件 (仅几秒钟)..." -ForegroundColor Cyan
    & $PyExe -m pip install -U -r (Join-Path $RootDir "backend\requirements.txt") -i https://pypi.tuna.tsinghua.edu.cn/simple --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[提示] 清华源连接异常，尝试官方 PyPI 源..." -ForegroundColor Yellow
        & $PyExe -m pip install -U -r (Join-Path $RootDir "backend\requirements.txt") --no-warn-script-location
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[错误] 界面依赖安装失败，请检查网络或代理设置后重试。" -ForegroundColor Red
            exit 1
        }
    }
}

# ---- 顺带拉起 MCP 桥接 (17861)，供 LibTV 桌面端等外部 Agent 调用 ----
# 用同一个已就绪的 $PyExe，独立最小化窗口运行；已在线则跳过，避免重复占用端口。
$BridgeScript = Join-Path $RootDir "backend\tmh3_studio\mcp\bridge.py"
if (Test-Path -LiteralPath $BridgeScript -PathType Leaf) {
    $bridgeOn = $false
    try {
        $bridgeOn = [bool](Get-NetTCPConnection -LocalPort 17861 -State Listen -ErrorAction SilentlyContinue)
    } catch {
        $bridgeOn = [bool](netstat -ano | Select-String ":17861\s+.*LISTENING")
    }
    if ($bridgeOn) {
        Write-Host "[MCP] 桥接已在运行 (127.0.0.1:17861)，跳过重复启动。" -ForegroundColor Green
    } else {
        # 独立无窗口运行：优先用同目录 pythonw.exe（不弹控制台黑框），缺失时退回 Hidden 窗口
        $PyDir = Split-Path -Parent $PyExe
        $BridgeExe = Join-Path $PyDir "pythonw.exe"
        if (-not (Test-Path -LiteralPath $BridgeExe -PathType Leaf)) { $BridgeExe = $PyExe }
        Start-Process -FilePath $BridgeExe -ArgumentList "`"$BridgeScript`" --port 17861" -WindowStyle Hidden
        Write-Host "[MCP] 已拉起桥接: http://127.0.0.1:17861/mcp （LibTV 选 Streamable HTTP）" -ForegroundColor Green
    }
}

Write-Host "[2/2] 正在打开 TMH3 Studio 清爽创作中台窗口，请稍候..." -ForegroundColor Green
$env:PYTHONPATH = (Join-Path $RootDir "backend")
$env:TMH3_STUDIO_ROOT = $RootDir
& $PyExe -m tmh3_studio
if ($LASTEXITCODE -ne 0) {
    Write-Host "[异常退出] 请截图上方报错信息以便排查。" -ForegroundColor Red
    exit 1
}
