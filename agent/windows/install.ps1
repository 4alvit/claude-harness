# User-level install helper for the Harness Device Agent on Windows.
# Run from an ordinary PowerShell prompt in the claude-harness checkout:
#   powershell -ExecutionPolicy Bypass -File agent\windows\install.ps1
# It creates a launcher in %LOCALAPPDATA%\HarnessAgent, copies the helper into
# the checkout vendor directory, and optionally adds a Startup launcher.
# It does not request administrator rights and does not start the agent.

param(
    [string]$RepoRoot = "",
    [switch]$Startup,
    [string]$HubUrl = ""
)

$ErrorActionPreference = "Stop"

if (-not $RepoRoot) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
$RepoRoot = (Resolve-Path $RepoRoot).Path
$agentScript = Join-Path $RepoRoot "bin\harness-agent"
if (-not (Test-Path -LiteralPath $agentScript)) {
    throw "bin\harness-agent was not found under $RepoRoot"
}

$python = $null
foreach ($candidate in @("python", "python3", "py")) {
    $command = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($command) { $python = $command.Source; break }
}
if (-not $python) {
    throw "Python 3.9+ is required. Install Python from python.org or the Microsoft Store, then rerun."
}
$versionText = & $python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($LASTEXITCODE -ne 0 -or -not $versionText) {
    throw "Python is not runnable: $python"
}
$parts = $versionText.Trim().Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 9)) {
    throw "Python 3.9 or newer is required; found $versionText"
}

$vendor = Join-Path $RepoRoot ".vendor\harness-device-agent\windows"
New-Item -ItemType Directory -Force -Path $vendor | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "HarnessAgentHelper.ps1") -Destination (Join-Path $vendor "HarnessAgentHelper.ps1") -Force

$appDir = Join-Path $env:LOCALAPPDATA "HarnessAgent"
New-Item -ItemType Directory -Force -Path $appDir | Out-Null
$launcher = Join-Path $appDir "harness-agent.cmd"
$registerLine = ""
if ($HubUrl) {
    $registerLine = "@echo off`r`n`"$python`" `"$agentScript`" register --hub `"$HubUrl`"`r`n"
}
$script = @"
@echo off
setlocal
if "%~1"=="" goto usage
"$python" "$agentScript" %*
exit /b %errorlevel%
:usage
echo Harness Device Agent
echo   Pair:    %~nx0 register --hub https://your-hub.example
echo   Run:     %~nx0 run
echo   Status:  %~nx0 status
echo   Help:    %~nx0 --help
exit /b 1
"@
Set-Content -LiteralPath $launcher -Value $script -Encoding ASCII

if ($Startup) {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $shortcutPath = Join-Path $startupDir "Harness Device Agent.lnk"
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $python
    $shortcut.Arguments = "`"$agentScript`" run"
    $shortcut.WorkingDirectory = $RepoRoot
    $shortcut.Description = "Harness Device Agent"
    $shortcut.Save()
    Write-Output "Startup shortcut created: $shortcutPath"
}

Write-Output "Helper installed: $(Join-Path $vendor 'HarnessAgentHelper.ps1')"
Write-Output "Launcher created: $launcher"
Write-Output "Pair this device: `"$launcher`" register --hub https://your-hub.example"
Write-Output "Then grant UI Automation/screen access if Windows prompts, and run: `"$launcher`" run"
