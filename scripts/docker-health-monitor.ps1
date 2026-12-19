#Requires -Version 5.1
<#
  Docker 健康监测（只记录，不重启，不改任何 Docker 设置）

  - 每次运行记录：引擎是否在线、三容器状态与健康、引擎停止/恢复时间与停机时长
  - 日志：.run/docker-health.log（JSON Lines，追加）
  - 最近一次结果：.run/docker-health-latest.json（供 status.ps1 显示）
  - 状态：.run/docker-health-state.json（记录上次引擎状态与 down_since）
  - 开机自启：只读检查 Docker Desktop 设置里的 AutoStart 字段，不修改

  用法：
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\docker-health-monitor.ps1
    powershell ... -File .\scripts\docker-health-monitor.ps1 -Simulate engine_down   # 模拟异常，不碰真实状态
#>
[CmdletBinding()]
param(
    [ValidateSet("none", "engine_down", "engine_restore", "container_unhealthy")]
    [string]$Simulate = "none"
)

$ErrorActionPreference = "Continue"
$root = Split-Path $PSScriptRoot -Parent
$runDir = Join-Path $root ".run"
if (-not (Test-Path $runDir)) { New-Item -ItemType Directory -Path $runDir | Out-Null }

$simulated = $Simulate -ne "none"
$logPath = if ($simulated) { Join-Path $runDir "docker-health.simulate.log" } else { Join-Path $runDir "docker-health.log" }
$statePath = Join-Path $runDir "docker-health-state.json"
$latestPath = Join-Path $runDir "docker-health-latest.json"
$containers = @("hrfde-postgres", "hrfde-redis", "hrfde-object-store")

function Read-State {
    if (Test-Path $statePath) {
        try { return Get-Content $statePath -Raw -Encoding utf8 | ConvertFrom-Json } catch { }
    }
    return [pscustomobject]@{ engine = "unknown"; down_since = $null }
}

function Write-Log([hashtable]$entry) {
    $line = ($entry | ConvertTo-Json -Compress -Depth 5)
    Add-Content -Path $logPath -Value $line -Encoding utf8
}

$now = (Get-Date).ToUniversalTime()
$stamp = $now.ToString("o")

# ---------- 引擎状态 ----------
$engine = "down"
$engineVersion = $null
if ($Simulate -ne "engine_down") {
    try {
        $engineVersion = (& docker version --format '{{.Server.Version}}' 2>$null | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $engineVersion) { $engine = "up" }
    } catch { $engine = "down" }
}
if ($Simulate -eq "engine_down") { $engine = "down" }

# ---------- 容器状态 ----------
$rows = @()
if ($engine -eq "up") {
    try {
        $fmt = '{{.Names}}|{{.State}}|{{if .State}}{{.Status}}{{end}}'
        $raw = & docker ps -a --format $fmt 2>$null
        $map = @{}
        foreach ($line in $raw) {
            if (-not $line) { continue }
            $parts = $line -split '\|'
            if ($parts.Count -ge 3) { $map[$parts[0]] = $parts[2] }
        }
        foreach ($name in $containers) {
            $status = $map[$name]
            $healthy = if (-not $status) { "missing" }
                       elseif ($status -match "\(healthy\)") { "healthy" }
                       elseif ($status -match "\(unhealthy\)") { "unhealthy" }
                       elseif ($status -match "\(health: starting\)") { "starting" }
                       elseif ($status -match "^Up") { "up_no_healthcheck" }
                       else { "not_running" }
            $rows += [pscustomobject]@{ name = $name; status = $status; health = $healthy }
        }
    } catch {
        Write-Warning "docker ps 失败：$($_.Exception.Message)"
    }
}

if ($Simulate -eq "container_unhealthy" -and $rows.Count -gt 0) {
    $rows[0].health = "unhealthy"
    $rows[0].status = "Up 2 hours (unhealthy)"
}

# ---------- 状态迁移 ----------
$prev = Read-State
# 模拟时构造“上一条记录”，真实状态文件不动
if ($Simulate -eq "engine_down") { $prev = [pscustomobject]@{ engine = "up"; down_since = $null } }
if ($Simulate -eq "engine_restore") {
    $prev = [pscustomobject]@{ engine = "down"; down_since = $now.AddSeconds(-300).ToString("o") }
}
$events = @()

if ($engine -eq "down") {
    if ($prev.engine -ne "down") {
        $events += [ordered]@{ event = "engine_down"; at = $stamp }
    }
    $newState = [ordered]@{ engine = "down"; down_since = if ($prev.down_since) { $prev.down_since } else { $stamp } }
} else {
    if ($prev.engine -eq "down") {
        $downSeconds = $null
        if ($prev.down_since) {
            try { $downSeconds = [int]($now - [datetime]::Parse($prev.down_since).ToUniversalTime()).TotalSeconds } catch { }
        }
        $events += [ordered]@{ event = "engine_restored"; at = $stamp; down_seconds = $downSeconds }
    }
    $newState = [ordered]@{ engine = "up"; down_since = $null }
}

$badContainers = @($rows | Where-Object { $_.health -notin @("healthy", "up_no_healthcheck") })
if ($badContainers.Count -gt 0) {
    $events += [ordered]@{ event = "container_unhealthy"; at = $stamp; containers = @($badContainers | ForEach-Object { "$($_.name):$($_.health)" }) }
}

# Docker Desktop 开机自启（只读）
$autoStart = "unknown"
$settingsFile = Join-Path $env:APPDATA "Docker\settings-store.json"
if (-not (Test-Path $settingsFile)) { $settingsFile = Join-Path $env:APPDATA "Docker\settings.json" }
if (Test-Path $settingsFile) {
    try {
        $cfg = Get-Content $settingsFile -Raw -Encoding utf8 | ConvertFrom-Json
        foreach ($k in @("AutoStart", "OpenUIOnStartupDisabled")) {
            if ($cfg.PSObject.Properties.Name -contains $k) {
                $autoStart = if ($k -eq "AutoStart") { [string]$cfg.$k } else { if ($cfg.$k) { "openUI_disabled" } else { "openUI_enabled" } }
                break
            }
        }
    } catch { $autoStart = "unreadable" }
}

$record = [ordered]@{
    at = $stamp
    simulated = $simulated
    engine = $engine
    engine_version = $engineVersion
    containers = $rows
    events = $events
    docker_autostart = $autoStart
}
Write-Log @{ ts = $stamp; kind = "tick"; simulated = $simulated; engine = $engine; containers = $rows; events = $events; autostart = $autoStart }

foreach ($e in $events) {
    Write-Log @{ ts = $stamp; kind = "event"; event = $e.event; detail = $e; simulated = $simulated }
}

if (-not $simulated) {
    ($newState | ConvertTo-Json -Compress) | Set-Content -Path $statePath -Encoding utf8
    ($record | ConvertTo-Json -Depth 6) | Set-Content -Path $latestPath -Encoding utf8
}

# ---------- 控制台摘要 ----------
Write-Host ("Docker 引擎：{0}{1}" -f $engine, $(if ($engineVersion) { "（$engineVersion）" } else { "" })) -ForegroundColor $(if ($engine -eq "up") { "Green" } else { "Red" })
foreach ($r in $rows) {
    $color = if ($r.health -in @("healthy", "up_no_healthcheck")) { "Green" } else { "Yellow" }
    Write-Host ("  {0,-22} {1}" -f $r.name, $r.health) -ForegroundColor $color
}
if ($events.Count -gt 0) {
    foreach ($e in $events) { Write-Host ("事件：{0}" -f ($e | ConvertTo-Json -Compress)) -ForegroundColor Yellow }
} else {
    Write-Host "无状态变化" -ForegroundColor DarkGray
}
Write-Host ("开机自启（只读）：{0}" -f $autoStart)
Write-Host ("日志：{0}" -f $logPath)
if ($simulated) { Write-Host "模拟模式：未写真实状态文件" -ForegroundColor Yellow }
