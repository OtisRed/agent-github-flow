# Run from the trusted, installed github-flow skill. No elevation or stored password.
[CmdletBinding()]
param([switch]$Install, [string]$PythonPath, [string]$PrepareRoot, [switch]$WatchReady)

$ErrorActionPreference = 'Stop'
$name = 'AGF cleanup'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$script = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'task.py')).Path
if (!$PythonPath) {
    $PythonPath = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
}
$python = (Get-Item -LiteralPath $PythonPath).FullName
if ($python -match 'WindowsApps' -or (Split-Path -Leaf $python) -ne 'python.exe') {
    throw 'Pass -PythonPath with a standalone Python 3.12+ python.exe outside WindowsApps'
}
& $python -I -B -c 'import sys; sys.exit(sys.version_info < (3,12))'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12+ required' }
$null = Get-Command git.exe, gh.exe -CommandType Application
$action = New-ScheduledTaskAction -Execute $python -Argument ('-I -B "' + $script + '" retry') -WorkingDirectory $PSScriptRoot
$triggers = @(
    New-ScheduledTaskTrigger -AtLogOn -User $user
    New-ScheduledTaskTrigger -Daily -At '12:00'
)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$definition = New-ScheduledTask -Action $action -Trigger $triggers -Principal $principal -Settings $settings -Description 'Retry approved AGF releases only'
if ($WatchReady -and !$PrepareRoot) { throw 'Specify -PrepareRoot for the AGF ready watcher' }
if ($PrepareRoot) {
    $root = (Resolve-Path -LiteralPath $PrepareRoot -ErrorAction Stop).ProviderPath
    Push-Location -LiteralPath $root
    try {
        & $python -I -B $script check-pilot
        if ($LASTEXITCODE -ne 0) { throw 'Expected a prepared AGF primary checkout' }
    } finally { Pop-Location }
    $name = 'AGF prepare'
    $action = New-ScheduledTaskAction -Execute $python -Argument ('-I -B "' + $script + '" prepare') -WorkingDirectory $root
    $definition = New-ScheduledTask -Action $action -Principal $principal -Settings $settings -Description 'On demand only: prepare reserved tasks in the trusted AGF primary checkout'
}
if ($WatchReady) {
    $name = 'AGF workspace requests'
    $action = New-ScheduledTaskAction -Execute $python -Argument ('-I -B "' + $script + '" poll-ready') -WorkingDirectory $root
    $everyMinute = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $definition = New-ScheduledTask -Action $action -Trigger $everyMinute -Principal $principal -Settings $settings -Description 'Prepare AGF workspaces for confirmed agent-ready handoffs'
}
if (!$Install) { return $definition }
$installed = Join-Path $HOME '.codex\skills\github-flow\scripts\task.py'
if ($script -ne $installed) { throw 'Invoke from the global github-flow skill' }
Register-ScheduledTask -TaskName $name -InputObject $definition -ErrorAction Stop
