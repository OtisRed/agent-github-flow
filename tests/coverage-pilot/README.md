# Pilot pomiaru skryptów

Próba obejmuje dwa utrzymywane skrypty i wyłącznie dane syntetyczne. Raporty każdej próby zapisuj we własnym, pustym katalogu pod `.tmp/<klucz-zadania>/`.

| Skrypt | Narzędzie | Wynik próby |
|---|---|---|
| `skills/todoist-krzysztof/scripts/validate-skill.ps1` | PowerShell na Windows i Pester 5.7.1 | 6 testów, 67 wykonanych z 69 poleceń rozpoznanych przez Pester |
| `skills/playwright/scripts/playwright_cli.sh` | Bash 5.2 i pułapka DEBUG | 6 testów, wykonane linie `4,6,7,8,11,12,13,15,16,21,22,23,25,27` |

```powershell
# Moduł Pester 5.7.1 musi być dostępny w PSModulePath.
pwsh -NoProfile -File tests/coverage-pilot/run-pester-coverage.ps1 -ReportDirectory .tmp/coverage-ps
```

```bash
bash tests/coverage-pilot/run-bash-coverage.sh .tmp/coverage-bash
```

Pester mierzy wykonane polecenia w skrypcie i eksportuje JaCoCo XML. Bash zachowuje numery wykonanych linii z wersjonowanej treści skryptu, bez szacowania mianownika za pomocą grep. Przypadki Bash używają wyłącznie tymczasowej atrapy `npx` lub pustego PATH. Sprawdzają argumenty, w tym spacje, oba warianty jawnej sesji, sesję ze środowiska oraz brak `npx`.

Oba raporty zapisują SHA w osobnym pliku. Pomiar nie obejmuje pokrycia gałęzi języka. Sprawdzone scenariusze są dowodem zachowania, ale nie są licznikiem pokrytych gałęzi. Raporty skryptów pozostają osobnym dowodem poza wskaźnikiem AGF w Sonarze. PowerShell pozostawił dwie pozycje do rozliczenia: domyślną ścieżkę wejścia i `exit 1` za `Write-Error` działającym z `ErrorActionPreference = 'Stop'`.

Z szerszego pomiaru pozostają do rozliczenia skrypty kopii, poświadczeń, Sonara i Harmonogramu, polecenia inline w workflow oraz wyznaczenie wiarygodnego mianownika dla Bash. Próba nie zmienia ich uruchamiania.
