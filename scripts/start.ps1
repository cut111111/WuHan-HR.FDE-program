#Requires -Version 5.1
<#
  一键启动：Docker 三容器 + API(8000) + Agent Worker。
  前端生产构建由 API 同源托管（apps/web/dist）；未构建时只提示，不自动构建。
  端口被占用时只报告，绝不杀进程。
#>
param(
    [switch]$SkipCompose,
    [switch]$SkipWorker
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$runDir = Join-Path $root ".run"
$apiDir = Join-Path $root "apps\api"
$webDist = Join-Path $root "apps\web\dist"
$python = Join-Path $apiDir ".venv\Scripts\python.exe"

function Write-Step($msg) { Write-Host "==> $msg" }
function Write-Warn($msg) { Write-Host "警告：$msg" -ForegroundColor Yellow }
function Write-Ok($msg) { Write-Host "OK  $msg" -ForegroundColor Green }

function Get-Listening([int]$port) {
    try {
        return Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
    } catch {
        return $null
    }
}

function Test-Http([string]$url, [int]$timeoutSec = 30) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) { return $true }
        } catch {
            Start-Sleep -Milliseconds 800
        }
    }
    return $false
}

if (-not (Test-Path $python)) {
    Write-Warn "找不到后端虚拟环境：$python（先按 README 安装依赖）"
    exit 1
}
New-Item -ItemType Directory -Force -Path $runDir | Out-Null

# 1. Docker
Write-Step "检查 Docker"
try {
    $ver = (& docker version --format "{{.Server.Version}}") 2>$null
    Write-Ok "Docker 引擎版本 $ver"
} catch {
    Write-Warn "Docker 未运行或不可用，请先启动 Docker Desktop"
    exit 1
}

# 2. 三容器
if (-not $SkipCompose) {
    Write-Step "启动 PostgreSQL / Redis / RustFS"
    Push-Location $root
    try {
        & docker compose up -d | Out-Host
    } finally {
        Pop-Location
    }
    Write-Step "等待容器 healthy（最多 90 秒）"
    $deadline = (Get-Date).AddSeconds(90)
    Push-Location $root
    try {
        while ((Get-Date) -lt $deadline) {
            $lines = & docker compose ps --format json 2>$null
            $healthy = 0
            foreach ($line in $lines) {
                if (-not $line) { continue }
                try {
                    $obj = $line | ConvertFrom-Json
                    if ($obj.Health -eq "healthy") { $healthy++ }
                } catch { }
            }
            if ($healthy -ge 3) { break }
            Start-Sleep -Seconds 3
        }
        & docker compose ps | Out-Host
    } finally {
        Pop-Location
    }
}

# 3. 端口占用检查（只报告）
$conflict = $false
foreach ($port in @(8000, 5173)) {
    $listen = Get-Listening $port
    if ($listen) {
        Write-Warn "端口 $port 已被占用（PID $($listen[0].OwningProcess)），不会自动结束该进程"
        $conflict = $true
    }
}
if ($conflict -and (Get-Listening 8000)) {
    Write-Warn "8000 被占用，无法启动 API。请先自行确认并释放端口。"
    exit 1
}

# 4. 静态前端
if (-not (Test-Path (Join-Path $webDist "index.html"))) {
    Write-Warn "未找到 apps\web\dist，API 将只提供接口。需要页面时执行：cd apps\web; npm install; npm run build"
} else {
    Write-Ok "前端生产构建存在，将由 API 在 http://127.0.0.1:8000/ 同源托管"
}

# 5. API
Write-Step "启动 API（127.0.0.1:8000）"
$api = Start-Process -FilePath $python `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $apiDir `
    -RedirectStandardOutput (Join-Path $runDir "api.log") `
    -RedirectStandardError (Join-Path $runDir "api.err.log") `
    -WindowStyle Hidden -PassThru
$api.Id | Out-File -FilePath (Join-Path $runDir "api.pid") -Encoding ascii

if (Test-Http "http://127.0.0.1:8000/health" 40) {
    Write-Ok "API 已就绪：http://127.0.0.1:8000/health"
} else {
    Write-Warn "API 40 秒内未就绪，查看日志：$runDir\api.err.log"
}

# 6. Worker
if (-not $SkipWorker) {
    Write-Step "启动 Agent Worker（Redis 队列）"
    $worker = Start-Process -FilePath $python -ArgumentList "-m", "app.worker" `
        -WorkingDirectory $apiDir `
        -RedirectStandardOutput (Join-Path $runDir "worker.log") `
        -RedirectStandardError (Join-Path $runDir "worker.err.log") `
        -WindowStyle Hidden -PassThru
    $worker.Id | Out-File -FilePath (Join-Path $runDir "worker.pid") -Encoding ascii
    Start-Sleep -Seconds 2
    if ($worker.HasExited) {
        Write-Warn "Worker 启动后立即退出，查看日志：$runDir\worker.err.log"
    } else {
        Write-Ok "Worker 运行中（PID $($worker.Id)）"
    }
}

Write-Host ""
Write-Host "访问入口：" -ForegroundColor Cyan
Write-Host "  工作台（生产构建）：http://127.0.0.1:8000/"
Write-Host "  健康状态          ：http://127.0.0.1:8000/health"
Write-Host "  接口文档          ：http://127.0.0.1:8000/docs"
Write-Host "停止：powershell -ExecutionPolicy Bypass -File scripts\stop.ps1"
