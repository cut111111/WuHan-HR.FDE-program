#Requires -Version 5.1
<#
  一键停止：只停本脚本启动的 API 与 Worker（按 .run 下 pid 文件）。
  默认不动 Docker 容器；需要停容器时显式加 -IncludeContainers。
  不删除容器、镜像、卷、数据文件。
#>
param(
    [switch]$IncludeContainers
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$runDir = Join-Path $root ".run"

function Stop-ByPidFile([string]$name) {
    $pidFile = Join-Path $runDir "$name.pid"
    if (-not (Test-Path $pidFile)) {
        Write-Host "跳过 $name：没有 pid 文件"
        return
    }
    $procId = (Get-Content $pidFile -Raw).Trim()
    if (-not $procId) { return }
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if (-not $proc) {
        Write-Host "$name 已不在运行（PID $procId）"
        Remove-Item $pidFile -Force
        return
    }
    try {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        Write-Host "已停止 $name（PID $procId）" -ForegroundColor Green
    } catch {
        Write-Host "停止 $name 失败：$_" -ForegroundColor Yellow
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}

Stop-ByPidFile "worker"
Stop-ByPidFile "api"

# 兜底：清理监听 8000 且命令行属于本工作台（app.main:app / app.worker）的残留进程
try {
    $conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
        $cmd = $p.CommandLine
        if ($cmd -and (($cmd -like "*hr-fde-workbench*") -or ($cmd -like "*app.main:app*"))) {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            Write-Host "已清理残留监听进程 PID $($p.ProcessId)" -ForegroundColor Green
        }
    }
    $workers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*app.worker*" }
    foreach ($w in $workers) {
        Stop-Process -Id $w.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "已清理残留 Worker PID $($w.ProcessId)" -ForegroundColor Green
    }
} catch {
    Write-Host "端口清理检查跳过：$_"
}

if ($IncludeContainers) {
    Push-Location $root
    try {
        Write-Host "停止容器（不删除容器、卷、数据）"
        & docker compose stop
    } finally {
        Pop-Location
    }
} else {
    Write-Host "Docker 容器保持运行（如需停止：scripts\stop.ps1 -IncludeContainers）"
}
