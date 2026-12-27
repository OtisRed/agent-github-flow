[CmdletBinding()]
param(
    [string]$Distribution = 'Ubuntu',
    [string]$LauncherPath = 'C:\Offline\Narzędzia\SonarQube\SonarQube.ps1'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$reports = Join-Path ([IO.Path]::GetTempPath()) "agf-sonar-$([guid]::NewGuid())"
$null = New-Item -ItemType Directory -Path $reports
$pythonReport = Join-Path $reports 'coverage.xml'
$javascriptReport = Join-Path $reports 'lcov.info'
$coverageSetup = @'
set -eu
export PYTHONDONTWRITEBYTECODE=1
export COVERAGE_FILE="$AGF_SONAR_REPORTS/.coverage"
export COVERAGE_RCFILE="$AGF_SONAR_REPORTS/.coveragerc"
cat > "$COVERAGE_RCFILE" <<'CONFIG'
[run]
source =
    src
    scripts
    skills
    spikes
relative_files = True
branch = True
omit =
    */test_*.py
CONFIG
# Load the wheel from the Linux filesystem to avoid slow child startup on DrvFS.
coverage_home=$(mktemp -d)
wheel=coverage-7.13.4-py3-none-any.whl
trap 'rm -f -- "$coverage_home/$wheel" "$coverage_home/sitecustomize.py" "$coverage_home/.coverage"; rmdir -- "$coverage_home"' EXIT
cp "$AGF_SONAR_REPORTS/$wheel" "$coverage_home/$wheel"
export PYTHONPATH="$coverage_home/$wheel"
run_coverage() {
    python3 -m coverage "$@"
}
'@
$coverageScript = @'
python3 -c "import cryptography, lxml.etree"
# The webhook tests start the receiver in a child Python process.
receiver_config="$AGF_SONAR_REPORTS/.receiver-coveragerc"
cp "$COVERAGE_RCFILE" "$receiver_config"
printf '\nsigterm = True\n' >> "$receiver_config"
AGF_MEASURE_RECEIVER=1 COVERAGE_RCFILE="$receiver_config" run_coverage run --parallel-mode -m unittest discover -s spikes/mikrus-webhook -p 'test_*.py'
AGF_MEASURE_CHILDREN=1 run_coverage run --parallel-mode -m unittest discover -s tests -p 'test_*.py'
# Measure the selected fixtures whose subprocesses do not inherit coverage run.
# The separate config uses absolute paths, including when a child changes cwd.
child_config="$AGF_SONAR_REPORTS/.child-coveragerc"
cat > "$child_config" <<CONFIG
[run]
source =
    $PWD/src
    $PWD/skills
branch = True
parallel = True
patch = _exit
CONFIG
printf 'import coverage\ncoverage.process_startup()\n' > "$coverage_home/sitecustomize.py"
COVERAGE_PROCESS_START="$child_config" PYTHONPATH="$PYTHONPATH:$coverage_home" \
    python3 -m unittest discover -s tests -p test_agf_executor_reply.py -k test_interpreter_exit_after_peer_disconnect
COVERAGE_PROCESS_START="$child_config" PYTHONPATH="$PYTHONPATH:$coverage_home" \
    python3 -m unittest discover -s tests -p test_worker_ledger.py -k test_interrupted_recovery_ref_preserves_both_uncertainties
COVERAGE_PROCESS_START="$child_config" PYTHONPATH="$PYTHONPATH:$coverage_home" \
    python3 -m unittest discover -s tests -p test_task_workspace.py -k test_isolated
# Merge the absolute child paths with the regular report's relative sources.
printf '\n[paths]\nsource =\n    src\n    %s/src\nskills =\n    skills\n    %s/skills\n' "$PWD" "$PWD" >> "$COVERAGE_RCFILE"
run_coverage combine
run_coverage xml -o "$AGF_SONAR_REPORTS/coverage.xml"
# Preserve the final newline when passed from PowerShell.
'@

$executorCoverageScript = @'
test "$(id -u)" -eq 0
# Only the fixed synthetic socket-executor fixture runs as root.
COVERAGE_FILE="$coverage_home/.coverage" run_coverage run -m unittest discover -s tests -p test_ondemand_executor.py -v
cat "$coverage_home/.coverage" > "$AGF_SONAR_REPORTS/.coverage.ondemand"
'@

$revision = (& git -C $root rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0) { throw "Revision lookup exited with $LASTEXITCODE." }

$previousWslEnv = $env:WSLENV
$previousReports = $env:AGF_SONAR_REPORTS
Push-Location -LiteralPath $root
try {
    & python -m pip download --only-binary=:all: --platform any --no-deps --disable-pip-version-check --dest $reports coverage==7.13.4
    if ($LASTEXITCODE -ne 0) { throw "Coverage download exited with $LASTEXITCODE." }
    $env:AGF_SONAR_REPORTS = $reports
    $env:WSLENV = (@($previousWslEnv, 'AGF_SONAR_REPORTS/p') | Where-Object { $_ }) -join ':'
    (($coverageSetup + "`n" + $executorCoverageScript).Replace([string][char]13, '')) |
        & wsl.exe -d $Distribution --user root -- bash --noprofile --norc -s
    if ($LASTEXITCODE -ne 0) { throw "Executor coverage exited with $LASTEXITCODE." }
    (($coverageSetup + "`n" + $coverageScript).Replace([string][char]13, '')) |
        & wsl.exe -d $Distribution -- bash -l -s
    if ($LASTEXITCODE -ne 0) { throw "Python coverage exited with $LASTEXITCODE." }

    [xml]$pythonCoverage = Get-Content -LiteralPath $pythonReport -Raw
    $totals = $pythonCoverage.DocumentElement
    if ([int]$totals.GetAttribute('branches-valid') -le 0) {
        throw 'Python coverage report contains no measured branches.'
    }
    $executorClass = $pythonCoverage.SelectSingleNode("//class[@filename='agf/deployment/project_executor.py']")
    if (!$executorClass -or -not $executorClass.SelectSingleNode("lines/line[@hits > 0]")) {
        throw 'Python coverage report contains no measured executor code.'
    }
    $childProbes = [ordered]@{
        'agf/deployment/release_runtime.py' = 'deployment succeeded, client disconnected'
        'worker_ledger.py' = 'UPDATE pending_deliveries SET ref_intent=1'
        'github-flow/scripts/task.py' = 'data["files"][name] = files[name]'
    }
    foreach ($file in $childProbes.Keys) {
        $sourceDirectory = if ($file.StartsWith('github-flow/')) { 'skills' } else { 'src' }
        $source = Join-Path $root "$sourceDirectory/$file"
        $match = @(Select-String -LiteralPath $source -SimpleMatch $childProbes[$file])
        if ($match.Count -ne 1 -or -not $pythonCoverage.SelectSingleNode(
                "//class[@filename='$file']/lines/line[@number='$($match[0].LineNumber)' and @hits > 0]")) {
            throw "Python coverage report contains no measured subprocess probe in $file."
        }
        Write-Output "Python subprocess coverage: $file line $($match[0].LineNumber)"
    }
    foreach ($module in 'delivery_inventory', 'controller_inventory') {
        $class = $pythonCoverage.SelectSingleNode("//class[@filename='github-flow/scripts/$module.py']")
        if (!$class -or -not $class.SelectSingleNode("lines/line[@hits > 0]") -or
            -not $class.SelectSingleNode("lines/line[@branch='true']")) {
            throw "Python coverage report contains no measured $module lines and branches."
        }
    }
    if ((& git -C $root rev-parse HEAD).Trim() -ne $revision) {
        throw 'Revision changed during coverage.'
    }
    $pythonTotals = [ordered]@{
        Revision = $revision
        PythonLinesCovered = $totals.GetAttribute('lines-covered')
        PythonLinesTotal = $totals.GetAttribute('lines-valid')
        PythonBranchesCovered = $totals.GetAttribute('branches-covered')
        PythonBranchesTotal = $totals.GetAttribute('branches-valid')
    }
    Write-Output ("Python coverage: " + ($pythonTotals | ConvertTo-Json -Compress))

    $nodeArguments = @(
        '--test', '--experimental-test-coverage', '--test-coverage-exclude=**/*.test.mjs'
        '--test-reporter=spec', '--test-reporter-destination=stdout'
        '--test-reporter=lcov', "--test-reporter-destination=$javascriptReport"
        'src/*.test.mjs', 'skills/github-flow/tests/*.test.mjs'
    )
    & node @nodeArguments
    if ($LASTEXITCODE -ne 0) { throw "JavaScript coverage exited with $LASTEXITCODE." }

    $scan = @{
        LauncherPath = $LauncherPath
        PythonCoverageReport = $pythonReport
        JavaScriptCoverageReport = $javascriptReport
    }
    & "$PSScriptRoot/sonar.ps1" @scan
} finally {
    $env:WSLENV = $previousWslEnv
    $env:AGF_SONAR_REPORTS = $previousReports
    Pop-Location
    $resolvedTemp = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\')
    $resolvedReports = (Resolve-Path -LiteralPath $reports).Path
    if ((Split-Path -Parent $resolvedReports) -eq $resolvedTemp -and
        (Split-Path -Leaf $resolvedReports) -match '^agf-sonar-[0-9a-f-]{36}$') {
        Remove-Item -LiteralPath $resolvedReports -Recurse
    }
}
