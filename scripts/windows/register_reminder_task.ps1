<#
.SYNOPSIS
    Registers or updates the WarrantyVault Daily Warranty Reminder Task in Windows Task Scheduler.
.DESCRIPTION
    Creates a scheduled task named 'WarrantyVault-Reminders' that executes daily at 00:00 (midnight local system time).
    Calls scripts\run_reminders.bat to ensure output logging, venv isolation, and exit code propagation.
.NOTES
    Requires administrative privileges to register system-level scheduled tasks.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "WarrantyVault-Reminders",
    [string]$DailyAt = "00:00:00",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

# Resolve absolute path to project root and batch file
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$BatScript = Join-Path $ProjectRoot "scripts\run_reminders.bat"

if (-not (Test-Path $BatScript)) {
    Write-Error "Script file not found: $BatScript"
    exit 1
}

Write-Host "Registering Windows Scheduled Task: '$TaskName'..." -ForegroundColor Cyan
Write-Host "Project Root: $ProjectRoot"
Write-Host "Target Script: $BatScript"
Write-Host "Schedule: Daily at $DailyAt"

# Action: Run cmd.exe /c scripts\run_reminders.bat
$Action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$BatScript`"" `
    -WorkingDirectory $ProjectRoot

# Trigger: Daily at midnight
$Trigger = New-ScheduledTaskTrigger `
    -Daily `
    -At $DailyAt

# Settings: Wake to run, restart on failure, allow on-demand run
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5)

# Principal: Run with standard privileges of current user
$Principal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive `
    -RunLevel Limited

try {
    # Check if task already exists
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing -and (-not $Force)) {
        Write-Host "Task '$TaskName' already exists. Updating task definition..." -ForegroundColor Yellow
    }

    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Principal $Principal `
        -Description "WarrantyVault automated warranty expiration reminder processor (OPS-001)" `
        -Force | Out-Null

    Write-Host "SUCCESS: Scheduled Task '$TaskName' registered successfully." -ForegroundColor Green
    Write-Host "Verification command: Get-ScheduledTask -TaskName '$TaskName'"
    Write-Host "Manual trigger test: Start-ScheduledTask -TaskName '$TaskName'"
}
catch {
    Write-Error "Failed to register scheduled task: $_"
    exit 1
}
