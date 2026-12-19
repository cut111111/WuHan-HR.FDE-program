#Requires -Version 5.1
<#
  一键状态：Docker 三容器、API、Worker、Web 入口、端口占用。
  只读检查，不修改任何状态。
#>
$ErrorActionPreference = "Continue"
$root = Split-Path $PSScriptRoot -Parent
$runDir = Join-Path $root ".run"

Write-Host "=== Docker 容器 ===" -ForegroundColor Cyan
Push-Location $root
try {
    & docker compose ps
} catch {
    Write-Host "docker compose 不可用"
} finally {
    Pop-Location
}

Write-Host ""
Write-Host "=== Docker 健康监测（只记录，不自动重启）===" -ForegroundColor Cyan
$latest = Join-Path $runDir "docker-health-latest.json"
$healthLog = Join-Path $runDir "docker-health.log"
if (Test-Path $latest) {
    try {
        $h = Get-Content $latest -Raw -Encoding utf8 | ConvertFrom-Json
        $color = if ($h.engine -eq "up") { "Green" } else { "Red" }
        Write-Host ("最近采样：{0}｜引擎 {1}｜开机自启 {2}" -f $h.at, $h.engine, $h.docker_autostart) -ForegroundColor $color
        foreach ($c in $h.containers) {
            $cc = if ($c.health -in @("healthy", "up_no_healthcheck")) { "Green" } else { "Yellow" }
            Write-Host ("  {0,-22} {1}" -f $c.name, $c.health) -ForegroundColor $cc
        }
        if ($h.events -and $h.events.Count -gt 0) {
            foreach ($e in $h.events) { Write-Host ("  事件：{0}" -f ($e | ConvertTo-Json -Compress)) -ForegroundColor Yellow }
        }
    } catch {
        Write-Host "健康采样文件读取失败：$($_.Exception.Message)" -ForegroundColor Yellow
    }
    if (Test-Path $healthLog) {
        $evts = @(Get-Content $healthLog -Encoding utf8 -Tail 200 | Where-Object { $_ -match '"kind":"event"' })
        if ($evts.Count -gt 0) {
            Write-Host ("  历史异常事件 {0} 条，最近 3 条：" -f $evts.Count) -ForegroundColor Yellow
            $evts | Select-Object -Last 3 | ForEach-Object { Write-Host ("    " + $_) }
        } else {
            Write-Host "  历史无异常事件" -ForegroundColor Green
        }
    }
} else {
    Write-Host "尚无采样：先跑 scripts\\docker-health-monitor.ps1" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "=== API 健康 ===" -ForegroundColor Cyan
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" -TimeoutSec 5
    $health | ConvertTo-Json -Depth 6
} catch {
    Write-Host "API 未响应：$($_.Exception.Message)" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "=== 本地进程 ===" -ForegroundColor Cyan
foreach ($name in @("api", "worker")) {
    $pidFile = Join-Path $runDir "$name.pid"
    if (Test-Path $pidFile) {
        $procId = (Get-Content $pidFile -Raw).Trim()
        $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($p) { Write-Host "$name 运行中（PID $procId）" -ForegroundColor Green }
        else { Write-Host "$name 已退出（pid 文件残留：$pidFile）" -ForegroundColor Yellow }
    } else {
        Write-Host "$name 未启动（无 pid 文件）"
    }
}

Write-Host ""
Write-Host "=== 端口 ===" -ForegroundColor Cyan
foreach ($port in @(5432, 6379, 9000, 9001, 8000, 5173)) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
        Write-Host ("{0,-5} 监听中 PID={1}" -f $port, $conn[0].OwningProcess) -ForegroundColor Green
    } catch {
        Write-Host ("{0,-5} 未监听" -f $port)
    }
}

Write-Host ""
Write-Host "=== 前端构建 ===" -ForegroundColor Cyan
$dist = Join-Path $root "apps\web\dist\index.html"
if (Test-Path $dist) { Write-Host "apps\web\dist 存在，由 API 同源托管 http://127.0.0.1:8000/" -ForegroundColor Green }
else { Write-Host "apps\web\dist 不存在：先在 apps\web 执行 npm run build" -ForegroundColor Yellow }
