# Pester 5 pilot: in-process coverage of skills/todoist-krzysztof/scripts/validate-skill.ps1
# Synthetic skill trees in TestDrive only. Windows PowerShell/pwsh on Windows (script uses '\' paths).
BeforeAll {
    $script:Target = (Resolve-Path "$PSScriptRoot/../../skills/todoist-krzysztof/scripts/validate-skill.ps1").Path
    function New-Skill([string]$Name, [scriptblock]$Mutate) {
        $r = Join-Path $TestDrive $Name
        foreach ($d in 'references', 'scripts') { $null = New-Item -ItemType Directory -Force (Join-Path $r $d) }
        Set-Content (Join-Path $r 'SKILL.md') "---`nname: todoist-krzysztof`ndescription: synthetic`n---`n**Ostatnia aktualizacja:** 2026-01-01 CEST`nSee references/core-rules.md"
        foreach ($f in 'core-rules', 'profile-routing', 'workflow-inbox', 'workflow-day', 'workflow-review') {
            Set-Content (Join-Path $r "references/$f.md") 'synthetic'
        }
        Set-Content (Join-Path $r 'references/task-system.md') 'czysty parent `epic` nie dostaje XS–XL i wnosi 0 pkt'
        Set-Content (Join-Path $r 'scripts/validate-skill.ps1') '# placeholder'
        if ($Mutate) { & $Mutate $r }
        $r
    }
}
Describe 'validate-skill.ps1 (synthetic)' {
    It 'valid tree -> JSON valid=true' {
        $out = & $Target -SkillPath (New-Skill 'ok') | ConvertFrom-Json
        $out.valid | Should -BeTrue
        $out.requiredFiles | Should -Be 8
    }
    It 'missing required file -> throws' {
        $r = New-Skill 'missing' { param($r) Remove-Item (Join-Path $r 'references/workflow-day.md') }
        { & $Target -SkillPath $r } | Should -Throw '*Brak pliku*'
    }
    It 'bad frontmatter + bad timestamp -> throws' {
        $r = New-Skill 'front' { param($r) Set-Content (Join-Path $r 'SKILL.md') 'no frontmatter' }
        { & $Target -SkillPath $r } | Should -Throw '*frontmatter*'
    }
    It 'SKILL.md >= 500 lines -> throws' {
        $r = New-Skill 'long' { param($r) Add-Content (Join-Path $r 'SKILL.md') (1..500 | ForEach-Object { 'x' }) }
        { & $Target -SkillPath $r } | Should -Throw '*500*'
    }
    It 'clock/stale/legacy/hard-id/dead-ref content -> throws' {
        $r = New-Skill 'content' { param($r)
            Set-Content (Join-Path $r 'references/core-rules.md') "o 10:30 wesele aktywne modules/projects.md ``ABCDEFGHIJKLMNOP`` references/nope.md" }
        { & $Target -SkillPath $r } | Should -Throw
    }
    It 'epic definition not unique -> throws' {
        $r = New-Skill 'epic' { param($r) Set-Content (Join-Path $r 'references/task-system.md') 'brak' }
        { & $Target -SkillPath $r } | Should -Throw '*epic*'
    }
}
