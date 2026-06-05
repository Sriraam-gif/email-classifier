# Registers two Windows scheduled tasks (run once, from this folder):
#   EmailClassifier      — every N minutes, classifies new mail
#   EmailClassifierDaily — once a day, learns from re-labels + writes a digest
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1 [-Minutes 5] [-DailyAt 07:00]
param(
    [int]$Minutes = 5,
    [string]$DailyAt = "07:00"
)
$run      = Join-Path $PSScriptRoot "run.ps1"
$runDaily = Join-Path $PSScriptRoot "run-daily.ps1"

function New-PSAction($script) {
    New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
}

# Every N minutes, indefinitely.
$trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
Register-ScheduledTask -TaskName "EmailClassifier" -Force `
    -Action (New-PSAction $run) -Trigger $trigger `
    -Description "Classify new Gmail every $Minutes minutes and apply AI/* labels."

# Once daily.
$dailyTrigger = New-ScheduledTaskTrigger -Daily -At $DailyAt
Register-ScheduledTask -TaskName "EmailClassifierDaily" -Force `
    -Action (New-PSAction $runDaily) -Trigger $dailyTrigger `
    -Description "Learn from manual re-labels and write a daily digest."

Write-Host "Registered EmailClassifier (every $Minutes min) and EmailClassifierDaily (daily at $DailyAt)."
Write-Host "Remove with: Unregister-ScheduledTask -TaskName EmailClassifier,EmailClassifierDaily -Confirm:`$false"
