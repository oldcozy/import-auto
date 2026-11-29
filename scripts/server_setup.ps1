# 써봄 서버 노트북에서 루다를 처음 올리거나 고친 코드를 다시 올릴 때 실행한다(여러 번 실행해도 된다).
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\server_setup.ps1 [-PublicUrl https://buy.oldcozy.com]
# 하는 일: 상태 점검(메모리·포트·Docker·Aside) → git pull → .env 없으면 만들기(비밀값은 화면에 안 보임)
#         → Docker 빌드·실행(프런트 3100, 백엔드 8100) → 알림 키 없으면 만들기 → 백엔드 응답 확인.
# 써봄 컨테이너·포트(3000/8000)는 건드리지 않는다. 3100·8100을 다른 프로그램이 쓰고 있으면 멈춘다.
param([string]$PublicUrl = "")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Say($t) { Write-Host "`n== $t" -ForegroundColor Cyan }
function NewSecret { -join ((1..48) | ForEach-Object { [char[]]"abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789" | Get-Random }) }

Say "상태 점검"
$o = Get-CimInstance Win32_OperatingSystem
"메모리 전체/남음 GB: {0} / {1}" -f [math]::Round($o.TotalVisibleMemorySize/1MB,1), [math]::Round($o.FreePhysicalMemory/1MB,1)
Get-Process | Sort-Object WS -Descending | Select-Object -First 8 Name, @{n='MB';e={[int]($_.WS/1MB)}} | Format-Table -AutoSize | Out-String | Write-Host
$docker = Get-Command docker -ErrorAction SilentlyContinue
"docker: " + $(if ($docker) { (docker --version) } else { "없음" })
"aside:  " + $(if (Get-Command aside -ErrorAction SilentlyContinue) { "있음" } else { "없음(나중에 설치)" })
$busy = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in 3100,8100
if (-not $docker) { throw "Docker가 없어요. Docker Desktop을 먼저 켜 주세요." }

Say "코드 받기"
git pull --ff-only
git log --oneline -1

Say ".env"
$envFile = Join-Path $root ".env"
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $root ".env.example") $envFile
    $c = Get-Content $envFile -Raw
    $c = $c -replace "(?m)^SESSION_SECRET=.*$", ("SESSION_SECRET=" + (NewSecret))
    $c = $c -replace "(?m)^AGENT_TOKEN=.*$", ("AGENT_TOKEN=" + (NewSecret))
    $c = $c -replace "(?m)^SESSION_DAYS=.*$", "SESSION_DAYS=180"
    $c = $c -replace "(?m)^TRUST_CF_CONNECTING_IP=.*$", "TRUST_CF_CONNECTING_IP=true"
    $c = $c -replace "(?m)^COOKIE_SECURE=.*$", "COOKIE_SECURE=true"
    [IO.File]::WriteAllText($envFile, $c, (New-Object Text.UTF8Encoding $false))
    "만들었어요(비밀값 자동 생성)."
} else { "이미 있어요." }
if ($PublicUrl) {
    $c = Get-Content $envFile -Raw
    $c = $c -replace "(?m)^PUBLIC_URL=.*$", ("PUBLIC_URL=" + $PublicUrl)
    [IO.File]::WriteAllText($envFile, $c, (New-Object Text.UTF8Encoding $false))
    "PUBLIC_URL=$PublicUrl"
}

Say "Docker 빌드·실행 (처음엔 몇 분 걸려요)"
$running = docker compose ps --status running --services 2>$null
if ($busy -and -not $running) { throw "3100 또는 8100 포트를 다른 프로그램이 쓰고 있어요: $($busy.LocalPort -join ',')" }
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { throw "docker compose가 실패했어요(위 글을 확인)" }

Say "알림 키"
$c = Get-Content $envFile -Raw
if ($c -notmatch "(?m)^VAPID_PRIVATE_KEY=\S") {
    $keys = docker compose exec -T backend python -m app.notify keys
    foreach ($line in $keys) {
        if ($line -match "^(VAPID_PUBLIC_KEY|VAPID_PRIVATE_KEY)=(.+)$") {
            $c = $c -replace ("(?m)^" + $Matches[1] + "=.*$"), $line.Trim()
        }
    }
    [IO.File]::WriteAllText($envFile, $c, (New-Object Text.UTF8Encoding $false))
    docker compose up -d
    "만들었어요."
} else { "이미 있어요." }

Say "확인"
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    try { $r = Invoke-RestMethod http://localhost:8100/api/health -TimeoutSec 3; if ($r.ok) { $ok = $true; break } } catch {}
    Start-Sleep 2
}
"백엔드 8100: " + $(if ($ok) { "응답함" } else { "응답 없음(docker compose logs backend 확인)" })
try { $code = (Invoke-WebRequest http://localhost:3100/login -UseBasicParsing -TimeoutSec 10).StatusCode } catch { $code = $_.Exception.Message }
"프런트 3100: $code"
docker stats --no-stream --format "{{.Name}}  {{.MemUsage}}" | Select-String "import-auto"
$users = docker compose exec -T backend python -c "from app.db import SessionLocal; from app import users; s=SessionLocal(); print(users.count_users(s))"
"계정 수: $users"
if ("$users".Trim() -eq "0") {
    Write-Host "`n다음: 계정 만들기(비밀번호는 직접 입력)" -ForegroundColor Yellow
    "  docker compose exec backend python -m app.users create --username son --display-name 아들 --admin"
    "  docker compose exec backend python -m app.users create --username mom --display-name 엄마"
}
Write-Host "`n끝. 이 창의 글을 보여 주세요." -ForegroundColor Green
