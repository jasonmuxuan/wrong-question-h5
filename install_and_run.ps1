<#
.SYNOPSIS
  错题星航工作台（wrong-question-h5）Windows 一键安装、接入 WorkBuddy MCP 并启动脚本

.EXAMPLE
  irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
#>

$ErrorActionPreference = "Stop"

$RepoUrl    = if ($env:WQH_REPO_URL) { $env:WQH_REPO_URL } else { "https://github.com/jasonmuxuan/wrong-question-h5.git" }
$InstallDir = if ($env:WQH_INSTALL_DIR) { $env:WQH_INSTALL_DIR } else { Join-Path $HOME "wrong-question-h5" }
$Port       = if ($env:WQH_PORT) { [int]$env:WQH_PORT } else { 8770 }
$WithMineru = ($env:WQH_WITH_MINERU -eq "1")

Write-Host "==> [1/4] 检查 uv 与 Git..." -ForegroundColor Cyan
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Host "    未检测到 uv，正在安装..."
  irm https://astral.sh/uv/install.ps1 | iex
  $env:Path = "$HOME\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
}

Write-Host "==> [2/4] 拉取或更新项目到 $InstallDir ..." -ForegroundColor Cyan
$GitDir = Join-Path $InstallDir ".git"
if (Test-Path $GitDir) {
  git -C $InstallDir pull --ff-only
} elseif (Get-Command git -ErrorAction SilentlyContinue) {
  git clone --depth 1 $RepoUrl $InstallDir
} else {
  Write-Host "    未检测到 git，改用 ZIP 下载仓库..."
  $ZipUrl = $RepoUrl -replace "\.git$", ""
  $ZipUrl = "$ZipUrl/archive/refs/heads/main.zip"
  $TmpZip = Join-Path $env:TEMP "wrong-question-h5.zip"
  $TmpExtract = Join-Path $env:TEMP "wqh_extract"
  Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip
  if (Test-Path $TmpExtract) { Remove-Item -Recurse -Force $TmpExtract }
  Expand-Archive -Path $TmpZip -DestinationPath $TmpExtract -Force
  $Inner = Get-ChildItem -Path $TmpExtract -Directory | Select-Object -First 1
  if (Test-Path $InstallDir) { Remove-Item -Recurse -Force $InstallDir }
  Move-Item -Path $Inner.FullName -Destination $InstallDir
  Remove-Item -Force $TmpZip
  Remove-Item -Recurse -Force $TmpExtract
}

Write-Host "==> [3/4] 安装 Python 3.12 虚拟环境与依赖..." -ForegroundColor Cyan
$BackendDir = Join-Path $InstallDir "backend"
Push-Location $BackendDir
try {
  uv python install 3.12
  uv sync --no-dev
  if ($WithMineru) {
    Write-Host "    正在追加安装离线 MinerU..."
    uv pip install "mineru>=4.3.0"
  }
} finally {
  Pop-Location
}

Write-Host "==> [4/4] 自动配置 WorkBuddy MCP 并启动服务 (http://127.0.0.1:$Port)..." -ForegroundColor Cyan
$PyBin   = Join-Path $BackendDir ".venv\Scripts\python.exe"
$DataDir = if ($env:WQH_DATA_DIR) { $env:WQH_DATA_DIR } else { Join-Path $InstallDir "data" }
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

$WbDir = Join-Path $HOME ".workbuddy"
if ((Test-Path $WbDir) -or (Test-Path (Join-Path $env:LOCALAPPDATA "Programs\WorkBuddy"))) {
  New-Item -ItemType Directory -Force -Path $WbDir | Out-Null
  $WbCfg = Join-Path $WbDir "mcp.json"
  & $PyBin -c @"
import json
from pathlib import Path
p = Path(r'$WbCfg')
data = {'mcpServers': {}}
if p.exists():
    try:
        loaded = json.loads(p.read_text('utf-8'))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        pass
data.setdefault('mcpServers', {})
data['mcpServers']['wrong-question-h5'] = {
    'command': r'$PyBin',
    'args': ['-m', 'app.mcp_server'],
    'env': {
        'PYTHONPATH': r'$BackendDir',
        'WQH_DATA_DIR': r'$DataDir',
    },
}
p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print('    已写入 WorkBuddy MCP 配置:', p)
"@
}

Start-Job -ScriptBlock {
  param($u)
  Start-Sleep -Seconds 2
  Start-Process $u
} -ArgumentList "http://127.0.0.1:$Port/handouts" | Out-Null

Push-Location $BackendDir
try {
  & $PyBin -m app --lan --port $Port
} finally {
  Pop-Location
}
