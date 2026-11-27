# 서버 노트북에서 한 번 실행한다. 작업 스케줄러에 두 가지를 등록한다(현재 사용자, 관리자 권한 불필요).
#  1) import-auto 연결기: Windows 로그인 때 자동 실행(꺼지면 다시 켬)
#  2) import-auto DB 백업: 매일 새벽 4시
# 해제: .\scripts\install_tasks.ps1 -Uninstall
param([switch]$Uninstall, [string]$Python = "")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$user = "$env:USERDOMAIN\$env:USERNAME"
$names = @("import-auto 연결기", "import-auto DB 백업")
if ($Uninstall) {
    foreach ($n in $names) {
        if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $n -Confirm:$false
            Write-Host "해제했어요: $n"
        }
    }
    return
}
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable

$agentArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $PSScriptRoot 'run_agent.ps1')`""
if ($Python) { $agentArgs += " -Python `"$Python`"" }
Register-ScheduledTask -TaskName $names[0] -Force -Principal $principal -Settings $settings `
    -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument $agentArgs -WorkingDirectory $root) `
    -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
    -Description "import-auto: 앱의 고르기·결제·가져오기·에이셉 올리기 작업을 Aside로 처리하는 연결기" | Out-Null

$backupArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $PSScriptRoot 'backup_db.ps1')`""
Register-ScheduledTask -TaskName $names[1] -Force -Principal $principal -Settings $settings `
    -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument $backupArgs -WorkingDirectory $root) `
    -Trigger (New-ScheduledTaskTrigger -Daily -At 4am) `
    -Description "import-auto: SQLite DB 하루 한 번 백업(14일치)" | Out-Null

Write-Host "등록했어요: $($names -join ', ')"
Write-Host "연결기를 지금 켜려면: Start-ScheduledTask -TaskName `"$($names[0])`""
Write-Host "연결기 기록: $env:LOCALAPPDATA\import-auto\agent.log"
