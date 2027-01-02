# Opcjonalne decyzje issue v10

Domyślnie działa dotychczasowy Python. Jedno pole rust_decision_repository_id na najwyższym poziomie prywatnej konfiguracji wskazuje numeryczne ID jednego aktywnego projektu. Python nadal sprawdza uprawnienia, potwierdza aktualność generacji, obsługuje PR i wykonuje zapisy.

Z katalogu decision uruchom cargo test --locked i cargo build --release --locked na Linux x86_64. Do prób użyj osobnej kopii repozytorium i umieść zbudowany plik w decision/agf-decision-v1 z prawami 0500 właściciela testu. Z katalogu głównego uruchom w izolacji bez sieci jako użytkownik nieuprzywilejowany kolejno poniższe polecenia. BASE to osobna kopia bazowej wersji Python.

```sh
python3 -IB decision/boundary.py "$BASE" base > /tmp/expected-issue.json
python3 -IB decision/boundary.py . disabled > /tmp/disabled-issue.json
python3 -IB decision/boundary.py . on > /tmp/actual-issue.json
cmp /tmp/expected-issue.json /tmp/disabled-issue.json
cmp /tmp/expected-issue.json /tmp/actual-issue.json
python3 -IB decision/boundary.py . faults
```

W produkcji zainstaluj wyłącznie sprawdzony plik wykonywalny pod /opt/agent-github-flow-mvp/decision-v10/agf-decision-v1 w katalogu należącym do root, oba z prawami 0755. Sprawdź SHA-256, dostęp do /proc/self/fd i pidfd z konta usługi. Proces dziedziczy UID kontrolera. Otrzymuje puste środowisko i zredukowaną ramkę na stdin. Nie instaluj skryptów testowych jako pomocnika.

Po wdrożeniu kontrolera sprawdź pełny SHA procesu. Włącz wybór projektu i zrestartuj kontroler. Sprawdź w dzienniku FLOW issue-decision-v1 accepted lub deferred. Błąd odracza zadanie o 30 sekund. Przy trwałych odroczeniach usuń pole wyboru i zrestartuj kontroler. Sprawdź kolejkę i skutek na tablicy przed ponowieniem. Zachowaj bieżącą SQLite.

## Odtworzenie odczytu karty Projects w izolacji

`agf-decision-v1 project-card-replay-v1` przyjmuje na stdin jedną
syntetyczną paczkę JSON z tożsamością repozytorium i issue oraz pełną
sekwencją stron REST. Projekt wskazują pola
`project_owner` i dodatnie `project_number`. Wymagane są też `owner`,
`repository`, `issue_node`, dodatnie `issue_number` oraz `pages`.
Każda strona podaje użyty `after` (na początku `null`), tablicę
`body` i tekst nagłówka `link` (pusty bez nagłówka).

Wynik `active` zawiera identyfikatory dopasowanej karty.
`needs-archive-lookup` informuje, że pełny odczyt nie wykazał aktywnej
karty i potrzebne jest dotychczasowe wyszukanie archiwum. Niejednoznaczność
lub niekompletna odpowiedź kończy polecenie błędem.
Polecenie testowe korzysta wyłącznie ze stdin.
