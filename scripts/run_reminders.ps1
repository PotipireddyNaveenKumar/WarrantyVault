<#
.SYNOPSIS
    WarrantyVault - Recurring Warranty Expiry Reminder Task Runner
.DESCRIPTION
    Executes the Flask 'check-reminders' command with error logging and exit code propagation.
    Suitable for Windows Task Scheduler and manual administrative execution.
#>
[CmdletBinding()]
param(
    [string]$TargetDate = "",
    [switch]$DryRun,
    [switch]$VerboseOutput
)

$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location -Path $ProjectDir

$LogDir = Join-Path $ProjectDir "logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir | Out-Null
}
$LogFile = Join-Path $LogDir "reminders.log"

$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $errMsg = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] ERROR: Python virtual environment not found at $PythonExe"
    Add-Content -Path $LogFile -Value $errMsg
    Write-Error $errMsg
    exit 1
}

$argsList = @("-m", "flask", "--app", "app", "check-reminders", "--verbose")
if ($TargetDate) {
    $argsList += @("--date", $TargetDate)
}
if ($DryRun) {
    $argsList += @("--dry-run")
}

$header = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting scheduled reminder check..."
Add-Content -Path $LogFile -Value "=============================================================================="
Add-Content -Path $LogFile -Value $header

$pinfo = New-Object System.Diagnostics.ProcessStartInfo
$pinfo.FileName = $PythonExe
$pinfo.Arguments = ($argsList -join " ")
$pinfo.WorkingDirectory = $ProjectDir
$pinfo.RedirectStandardOutput = $true
$pinfo.RedirectStandardError = $true
$pinfo.UseShellExecute = $false
$pinfo.CreateNoWindow = $true

$process = New-Object System.Diagnostics.Process
$process.StartInfo = $pinfo

try {
    $process.Start() | Out-Null
    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()
    $process.WaitForExit()
    $exitCode = $process.ExitCode

    if ($stdout) {
        Add-Content -Path $LogFile -Value $stdout.Trim()
        Write-Output $stdout.Trim()
    }
    if ($stderr) {
        Add-Content -Path $LogFile -Value "[STDERR] $stderr"
        if ($exitCode -ne 0) {
            Write-Warning $stderr
        }
    }

    $footer = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Reminder check completed with exit code $exitCode."
    Add-Content -Path $LogFile -Value $footer
    Add-Content -Path $LogFile -Value "=============================================================================="

    exit $exitCode
}
catch {
    $err = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] EXCEPTION: $_"
    Add-Content -Path $LogFile -Value $err
    Write-Error $err
    exit 1
}

