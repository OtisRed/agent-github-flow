[CmdletBinding()]
param(
    [ValidateSet('Setup', 'Analyze')][string]$Action = 'Analyze',
    [string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot),
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$')][string]$ProjectKey,
    [ValidatePattern('^[A-Za-z0-9_./-]+(,[A-Za-z0-9_./-]+)*$')][string]$Sources,
    [string]$PythonCoverageReport,
    [string]$JavaScriptCoverageReport,
    [string]$LauncherPath = 'C:\Offline\Narzędzia\SonarQube\SonarQube.ps1'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$config = Join-Path $root 'sonar-project.properties'
if (!(Test-Path -LiteralPath $config -PathType Leaf)) {
    if ($Action -ne 'Setup' -or !$ProjectKey -or !$Sources) {
        throw 'Add sonar-project.properties or run Setup with -ProjectKey and -Sources.'
    }
    foreach ($source in ($Sources -split ',')) {
        if ([IO.Path]::IsPathRooted($source) -or '..' -in ($source -split '/') -or
            !(Test-Path -LiteralPath (Join-Path $root $source) -PathType Container)) {
            throw 'Each source must be a relative directory inside the repository.'
        }
    }
    New-Item -ItemType File -Path $config -Value "sonar.projectKey=$ProjectKey`nsonar.sources=$Sources`n" | Out-Null
}
$settings = Get-Content -LiteralPath $config -Encoding UTF8
$keyLines = @($settings | Where-Object { $_ -match '^\s*sonar\.projectKey\s*=' })
if ($keyLines.Count -ne 1 -or $keyLines[0] -notmatch '^\s*sonar\.projectKey\s*=\s*([A-Za-z0-9][A-Za-z0-9._-]{0,99})\s*$') {
    throw 'Set one valid sonar.projectKey in sonar-project.properties.'
}
$key = $Matches[1]
if ($ProjectKey -and $key -cne $ProjectKey) { throw 'Existing configuration uses a different project key.' }
$server = 'http://127.0.0.1:9000'
$state = Join-Path $env:LOCALAPPDATA 'SonarQube-Projects'
$tokenPath = Join-Path $state "$key.dpapi"
$projectUrl = "$server/dashboard?id=$key"

function Get-ProjectToken {
    $secret = (Get-Content -LiteralPath $tokenPath -Raw).Trim() | ConvertTo-SecureString
    try { [pscredential]::new('sonar', $secret).GetNetworkCredential().Password }
    finally { $secret.Dispose() }
}

# Keep the provisioner credential out of the scanner and out of stored files.
& $LauncherPath -Action Start | Out-Null
if ($Action -eq 'Setup') {
    if (Test-Path -LiteralPath $tokenPath -PathType Leaf) {
        $auth = Invoke-RestMethod "$server/api/authentication/validate" -Headers @{Authorization = 'Bearer ' + (Get-ProjectToken)} -TimeoutSec 15
        if (!$auth.valid) { throw 'Saved analysis token is invalid. Follow the credential recovery steps before retrying Setup.' }
        [pscustomobject]@{ project = $key; setup = 'reused'; url = $projectUrl }
        return
    }

    $setupToken = $env:SONAR_SETUP_TOKEN
    if ([string]::IsNullOrWhiteSpace($setupToken)) {
        $secret = Read-Host 'SonarQube user token for setup' -AsSecureString
        try { $setupToken = [pscredential]::new('sonar', $secret).GetNetworkCredential().Password }
        finally { $secret.Dispose() }
    }
    $headers = @{ Authorization = 'Bearer ' + $setupToken }
    $found = Invoke-RestMethod "$server/api/projects/search?projects=$key" -Headers $headers -TimeoutSec 15
    $existing = @($found.components | Where-Object key -eq $key).Count -gt 0
    if (!$existing) {
        Invoke-RestMethod "$server/api/projects/create" -Method Post -Headers $headers -ContentType 'application/x-www-form-urlencoded' -Body @{
            name = $key
            project = $key
            visibility = 'private'
        } -TimeoutSec 15 | Out-Null
    }

    $null = New-Item -ItemType Directory -Path $state -Force
    $tokenName = "local-$key-$env:COMPUTERNAME"
    $issued = Invoke-RestMethod "$server/api/user_tokens/generate" -Method Post -Headers $headers -ContentType 'application/x-www-form-urlencoded' -Body @{
        name = $tokenName
        type = 'PROJECT_ANALYSIS_TOKEN'
        projectKey = $key
    } -TimeoutSec 15
    if ([string]::IsNullOrWhiteSpace($issued.token)) { throw 'SonarQube did not return a project analysis token.' }

    $secret = ConvertTo-SecureString $issued.token -AsPlainText -Force
    $pending = Join-Path $state ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        $secret | ConvertFrom-SecureString | Set-Content -LiteralPath $pending
        Move-Item -LiteralPath $pending -Destination $tokenPath
    } finally {
        $secret.Dispose()
        if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending }
    }
    [pscustomobject]@{ project = $key; setup = 'configured'; existingProject = $existing; url = $projectUrl }
    return
}

if (!(Test-Path -LiteralPath $tokenPath -PathType Leaf)) { throw 'Run -Action Setup first.' }
$coverageArguments = @()
foreach ($item in @(
    @{ Path = $PythonCoverageReport; Key = 'sonar.python.coverage.reportPaths' }
    @{ Path = $JavaScriptCoverageReport; Key = 'sonar.javascript.lcov.reportPaths' }
)) {
    if (!$item.Path) { continue }
    $file = Get-Item -LiteralPath $item.Path -ErrorAction Stop
    if ($file.PSIsContainer -or $file.Length -eq 0) { throw "Empty or invalid coverage report: $($item.Path)" }
    $coverageArguments += "-D$($item.Key)=$($file.FullName)"
}
$scanner = Get-Command npx.cmd -CommandType Application
$report = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N') + '.sonar-task')
$oldToken = $env:SONAR_TOKEN
$oldSetupToken = $env:SONAR_SETUP_TOKEN
Push-Location -LiteralPath $root
try {
    $env:SONAR_TOKEN = Get-ProjectToken
    $env:SONAR_SETUP_TOKEN = $null
    & $scanner.Source --yes '@sonar/scan@5.0.1' "-Dsonar.host.url=$server" "-Dsonar.scanner.metadataFilePath=$report" @coverageArguments
    if ($LASTEXITCODE) { throw "SonarScanner exited with $LASTEXITCODE." }

    $taskId = (ConvertFrom-StringData (Get-Content -LiteralPath $report -Raw)).ceTaskId
    if ($taskId -notmatch '^[A-Za-z0-9_-]+$') { throw 'Scanner metadata does not contain a valid task ID.' }
    $headers = @{ Authorization = 'Bearer ' + $env:SONAR_TOKEN }
    $deadline = [DateTime]::UtcNow.AddMinutes(5)
    do {
        $task = (Invoke-RestMethod "$server/api/ce/task?id=$taskId" -Headers $headers -TimeoutSec 15).task
        if ($task.componentKey -ne $key) { throw 'Compute Engine task belongs to another project.' }
        if ($task.status -eq 'SUCCESS') {
            $latestCognitiveComplexity = $null
            try {
                $metricsUrl = "$server/api/measures/component?component=$key&metricKeys=cognitive_complexity"
                $measures = (Invoke-RestMethod $metricsUrl -Headers $headers -TimeoutSec 15).component.measures
                $value = ($measures | Where-Object metric -eq 'cognitive_complexity').value
                if ($value -notmatch '^\d+$') { throw 'No cognitive complexity measure.' }
                $latestCognitiveComplexity = [int]$value
            } catch {
                Write-Warning 'SonarQube processed the report, but cognitive complexity could not be read.'
            }
            [pscustomobject]@{
                project = $key
                processing = $task.status
                task = $taskId
                url = $projectUrl
                latestCognitiveComplexity = $latestCognitiveComplexity
                cognitiveComplexityUrl = "$server/component_measures?id=$key&metric=cognitive_complexity"
            }
            return
        }
        if ($task.status -notin 'IN_PROGRESS', 'PENDING') { throw "Compute Engine status: $($task.status)." }
        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Timed out waiting for Compute Engine. Check the project dashboard before submitting again.'
} finally {
    $env:SONAR_TOKEN = $oldToken
    $env:SONAR_SETUP_TOKEN = $oldSetupToken
    Pop-Location
    if (Test-Path -LiteralPath $report) { Remove-Item -LiteralPath $report }
}
