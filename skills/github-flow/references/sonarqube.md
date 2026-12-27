# Lokalny SonarQube na żądanie

Wspólny lokalny serwer SonarQube działa pod http://127.0.0.1:9000.
Uruchamia go istniejący launcher Windows. Sonar jest opcjonalną diagnostyką
projektu. Kontrole admission, CI oraz smoke mają własny kontrakt.

## Podłącz AGF

1. Upewnij się, że masz Docker Desktop, Node.js, npm i lokalny launcher
   SonarQube. Domyślna ścieżka launchera to
   `C:\Offline\Narzędzia\SonarQube\SonarQube.ps1`. Możesz wskazać inną
   ścieżkę za pomocą `-LauncherPath`.
2. Uruchom `./scripts/sonar.ps1 -Action Setup`. Przy pierwszym podpięciu
   skrypt poprosi w ukrytym polu o token użytkownika SonarQube z dostępem
   administracyjnym do projektów i uprawnieniem do analizy. Setup wyszukuje
   dokładny klucz z `sonar-project.properties`, tworzy prywatny projekt, jeśli
   go brakuje, i wystawia osobny token analizy tego projektu. Token analizy
   zapisuje zaszyfrowany przez Windows DPAPI dla bieżącego użytkownika w
   `%LOCALAPPDATA%\SonarQube-Projects`. Token setupu służy wyłącznie do
   jednorazowego podpięcia.
3. Uruchom `./scripts/sonar.ps1`. Skrypt uruchomi SonarQube, użyje przypiętej
   wersji SonarScanner for NPM i poczeka na przetworzenie analizy. Sprawdź
   wynik i Quality Gate w panelu z linku. Wynik przetwarzania `SUCCESS`
   oznacza zapis analizy. Jakość kodu ocenia osobny Quality Gate.
4. Po odczycie wyników możesz zatrzymać SonarQube przez launcher
   z `-Action Stop`. Zatrzymanie wspólnego serwera zostaw użytkownikowi,
   żeby zbieżne analizy mogły się zakończyć.

Jeżeli zapisany token nadal działa, kolejne uruchomienia Setup zwracają
`reused`. Przy utracie pliku DPAPI, zmianie konta Windows lub unieważnieniu
tokenu najpierw sprawdź nazwę projektowego tokenu w panelu
(`local-<klucz>-<nazwa-komputera>`). Cofnij dokładnie ten poprzedni token,
odłóż niedziałający plik DPAPI i ponów Setup. Przy niepewnym wyniku zapisu
najpierw sprawdź stan w panelu.

### Pokrycie testami w AGF

Uruchom `./scripts/sonar-coverage.ps1` z checkoutu AGF, aby przed skanem
wykonać testy Pythona w WSL i testy JavaScript w Node.js 22. Potrzebujesz
Ubuntu w WSL z Pythonem 3 i modułami `cryptography` i `lxml` oraz Pythona z pip w
Windows. Inną dystrybucję wskaż przez `-Distribution`. Skrypt pobiera
przypięty pakiet coverage przez Windows i uruchamia go w WSL.

Skrypt generuje świeży raport Cobertura XML z liniami i gałęziami Pythona
oraz LCOV dla JavaScriptu. Osobno zbiera pokrycie procesu odbiornika webhooków
uruchamianego przez testy. Sonar klasyfikuje plik tych testów jako testy.
Przed porównywaniem raportów sprawdź ten sam zakres i sposób pomiaru.
W wyniku zapisz liczbę pokrytych i wszystkich linii oraz gałęzi Pythona. Przerywa przed skanem,
jeśli testy się nie powiodą albo raportu brakuje. Raporty są usuwane po
zakończeniu. Użyj lokalnej dystrybucji WSL przeznaczonej do testów. Skrypt
uruchamia w osobnym procesie root wyłącznie syntetyczny test wykonawcy
(`test_ondemand_executor.py`) i łączy jego pokrycie z pomiarem pozostałych
testów. Standardowe zestawy działają z uprawnieniami użytkownika WSL.
Próby wymagające dodatkowego checkoutu integracyjnego są pomijane.

Standardowe `./scripts/sonar.ps1` nadal służy do szybkiej analizy statycznej.
Aby odświeżyć w tym samym projekcie również pokrycie, użyj polecenia z tej
sekcji. Zewnętrzne raporty można podać do `sonar.ps1` przez
`-PythonCoverageReport` i `-JavaScriptCoverageReport`.

### Złożoność kognitywna

Po przetworzeniu skanu skrypt pokazuje `latestCognitiveComplexity` oraz
link do widoku miary w SonarQube. Jest to suma z najnowszej dostępnej
analizy projektu. Spadek sumy zależy również od zakresu skanu, więc
porównuj ten sam moduł lub plik przy tych samych ustawieniach.
W widoku miary otwórz pliki o wysokiej wartości i sprawdź, które
zagnieżdżone decyzje utrudniają zmianę lub testowanie. Brak odczytu
miary oznacza pustą wartość i ostrzeżenie. Bramka jakości ma osobny wynik.

## Podłącz kolejny projekt

1. Możesz wygenerować konfigurację przez Setup z parametrami `-RepositoryRoot <ścieżka-repo> -ProjectKey <unikalny-klucz> -Sources <katalogi>`. Przejrzyj wygenerowany plik. Jeśli wolisz ustawić szczegóły od razu, dodaj do repozytorium `sonar-project.properties` z własnym
   `sonar.projectKey`, rzeczywistymi ścieżkami `sonar.sources` i ewentualnie
   `sonar.tests` oraz raportem pokrycia. Użyj wzoru AGF. Dodaj
   `/.scannerwork/` do ignorowanych plików.
2. Dla projektu obsługiwanego przez ten sam skaner uruchom wspólny
   skrypt z wersji AGF z `-RepositoryRoot <ścieżka-repo>` i
   `-Action Setup`. Powtórz z `-Action Analyze`. Typowy projekt może
   udostępnić własne krótkie polecenie ustawiające swój katalog. Repozytorium
   używające innego skanera zachowuje własną ścieżkę analizy.
3. Potwierdź zgodny klucz, wynik Compute Engine i link do wyników. VSone
   korzysta ze swojego istniejącego `sonar:agent`.

[Parametry analizy](https://docs.sonarsource.com/sonarqube-community-build/analyzing-source-code/analysis-parameters/parameters-not-settable-in-ui) ·
[Tokeny projektu](https://docs.sonarsource.com/sonarqube-community-build/user-guide/managing-tokens)
