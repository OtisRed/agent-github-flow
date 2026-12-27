# Usage (repo root, Windows): pwsh -NoProfile -File tests/coverage-pilot/run-pester-coverage.ps1
#Requires -Modules @{ ModuleName = 'Pester'; RequiredVersion = '5.7.1' }
param([Parameter(Mandatory)][string]$ReportDirectory)
$ErrorActionPreference = 'Stop'
$output = (Resolve-Path -LiteralPath $ReportDirectory).Path
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$revision = git -C $root rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Cannot determine Git revision' }
if (Test-Path (Join-Path $output 'agf-pester-coverage.xml')) { throw 'Report already exists' }
$c = New-PesterConfiguration
$c.Run.PassThru = $true
$c.Run.Path = "$PSScriptRoot/validate-skill.Tests.ps1"
$c.CodeCoverage.Enabled = $true
$c.CodeCoverage.Path = "$PSScriptRoot/../../skills/todoist-krzysztof/scripts/validate-skill.ps1"
$c.CodeCoverage.OutputFormat = 'JaCoCo'
$c.CodeCoverage.OutputPath = Join-Path (Resolve-Path -LiteralPath $ReportDirectory).Path 'agf-pester-coverage.xml'
$c.Output.Verbosity = 'Detailed'
$r = Invoke-Pester -Configuration $c
if ($r.Result -ne 'Passed' -or $r.CodeCoverage.CommandsExecutedCount -lt 1) { throw 'Pester coverage pilot failed' }
"Commands analyzed/executed: $($r.CodeCoverage.CommandsAnalyzedCount)/$($r.CodeCoverage.CommandsExecutedCount)"
$r.CodeCoverage.CommandsMissed | Select-Object Line, Command | Format-Table -AutoSize
"JaCoCo: $($c.CodeCoverage.OutputPath.Value)"

[IO.File]::WriteAllText((Join-Path $output 'powershell-revision.txt'), $revision + [char]10)
