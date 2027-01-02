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

## Odczyt Projects przez brokera w profilu PostgreSQL

Opcjonalne pole `project_reader` profilu wydania przyjmuje
`{"repository_id": 123, "binary": "/opt/agent-github-flow-mvp/project-reader/agf-decision-v1"}`.
ID musi wskazywać jednego z już aktywnych workerów Rust. Ścieżka wskazuje
osobną, zaufaną binarkę z poleceniem `project-card-broker-v1`. Zmiana
nie wymaga podmiany pliku binarnego pozostałych workerów. Opcjonalne
pole `persistent` o wartości `true` w `project_reader` wybiera protokół
`project-card-broker-v2` i utrzymuje jeden proces między odczytami.
Powrót do wartości `false` przywraca proces jednorazowy. Usunięcie pola
`project_reader` przywraca Python. W obu przypadkach wczytanie zmiany
wymaga ponownego startu kontrolera.

Broker usuwa kanał przy błędzie lub przekroczeniu budżetu odczytu.
Kolejna próba korzysta z nowego procesu i zaczyna od pierwszej strony.
Wynik z przerwanej odpowiedzi nie jest używany.

Broker zachowuje poświadczenie Projects i otwiera wyłącznie listę kart
swojego projektu. W trybie Rust przekazuje surowe strony po dedykowanym
gnieździe z limitem 8 MB na stronę i 16 MB na odczyt. Weryfikacja statusu,
sprawdzenie archiwum po pełnym odczycie bez wyniku i operacje zapisowe
nadal przechodzą przez istniejący broker. W statystykach `rust-full`
i `rust-fallback` oznaczają pełne odczyty obsłużone przez Rust.
`reuse` i `shortcut` obejmują istniejące krótkie odczyty.

Po zbudowaniu binarki Linux sprawdź parytet na syntetycznych odpowiedziach,
uruchamiając z głównego katalogu repozytorium polecenie
`AGF_PROJECT_READER_BINARY=/absolute/path/agf-decision-v1 python3 -B -m unittest discover -s tests -p test_project_reader.py`.
