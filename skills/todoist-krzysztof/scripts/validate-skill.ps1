param(
    [string]$SkillPath = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $SkillPath).Path
$errors = @()
$required = @(
    'SKILL.md',
    'references/core-rules.md',
    'references/task-system.md',
    'references/profile-routing.md',
    'references/workflow-inbox.md',
    'references/workflow-day.md',
    'references/workflow-review.md',
    'scripts/validate-skill.ps1'
)

foreach ($relative in $required) {
    if (-not (Test-Path -LiteralPath (Join-Path $root $relative.Replace('/', '\')))) {
        $errors += "Brak pliku: $relative"
    }
}

$skillFile = Join-Path $root 'SKILL.md'
if (Test-Path -LiteralPath $skillFile) {
    $skill = Get-Content -Raw -LiteralPath $skillFile
    $lines = Get-Content -LiteralPath $skillFile
    if ($lines.Count -ge 500) { $errors += 'SKILL.md ma co najmniej 500 linii.' }
    if ($skill -notmatch '(?s)^---\r?\nname:\s*todoist-krzysztof\r?\ndescription:\s*.+?\r?\n---') {
        $errors += 'Niepoprawny frontmatter SKILL.md.'
    }
    if ($skill -notmatch 'Ostatnia aktualizacja:\*\* \d{4}-\d{2}-\d{2} CEST') {
        $errors += 'Niepoprawny format timestampu SKILL.md.'
    }
}

$textFiles = Get-ChildItem -LiteralPath $root -File -Recurse -Filter '*.md'
$clockPattern = '\b(?:[01]?\d|2[0-3]):[0-5]\d\b'
$stalePattern = '(?i)narzeczon|wiecz[oó]r kawalersk|wesele.*aktywn|priorytetowy projekt 2026'
$legacyPattern = '(?i)modules/(?:protocols|projects|task-conventions)\.md'
$hardIdPattern = '`[0-9A-Za-z]{16,}`'

foreach ($file in $textFiles) {
    $content = Get-Content -Raw -LiteralPath $file.FullName
    $relative = $file.FullName.Substring($root.Length).TrimStart('\')
    if ($content -match $clockPattern) { $errors += "Konkretna godzina w $relative" }
    if ($content -match $stalePattern) { $errors += "Nieaktualny kontekst w $relative" }
    if ($content -match $legacyPattern) { $errors += "Odwołanie do starej architektury w $relative" }
    if ($content -match $hardIdPattern) { $errors += "Twardo zapisany długi identyfikator w $relative" }
}

$allMarkdown = (Get-ChildItem -LiteralPath $root -File -Recurse -Filter '*.md' | ForEach-Object { Get-Content -Raw -LiteralPath $_.FullName }) -join "`n"
$references = [regex]::Matches($allMarkdown, '(?:references|scripts)/[A-Za-z0-9._/-]+') | ForEach-Object Value | Sort-Object -Unique
foreach ($reference in $references) {
    if (-not (Test-Path -LiteralPath (Join-Path $root $reference.Replace('/', '\')))) {
        $errors += "Martwe odwołanie: $reference"
    }
}

$canonicalEpic = Get-ChildItem -LiteralPath $root -File -Recurse -Filter '*.md' | Where-Object {
    (Get-Content -Raw -LiteralPath $_.FullName) -match 'czysty parent `epic`[^\r\n]*nie dostaje XS–XL[^\r\n]*wnosi 0 pkt'
}
if (@($canonicalEpic).Count -ne 1 -or $canonicalEpic.Name -ne 'task-system.md') {
    $errors += 'Pełna definicja punktacji epic nie ma jednego źródła w task-system.md.'
}

if ($errors.Count -gt 0) {
    $errors | ForEach-Object { Write-Error $_ }
    exit 1
}

[ordered]@{
    valid = $true
    root = $root
    requiredFiles = $required.Count
    markdownFiles = @(Get-ChildItem -LiteralPath $root -File -Recurse -Filter '*.md').Count
} | ConvertTo-Json
