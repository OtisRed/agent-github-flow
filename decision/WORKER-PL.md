# AGF #1035: pojedynczy proces obsługi zgłoszeń v12

**Domyślnie wyłączony. Nie jest to zgoda na wdrożenie.** Podstawa: https://github.com/OtisRed/agent-github-flow/tree/019a205e66c2bddd208581e085d9b12bbdfc1b0c . Zmiana dotyczy tylko AGF na Linuksie. Zmienia schemat SQLite wyłącznie po aktywacji. Nie uruchamiaj drugiego kontrolera, usługi równoległej ani pilota v9.

## Podział odpowiedzialności

- Istniejący kontroler Pythona utrzymuje wyłączną blokadę pliku stanu i jako jedyny wybiera pozycję metodą Store.next_pending. Nadal odpowiada za odbiór webhooków, kolejkę FIFO z rotacją, istniejący adapter GitHub, limity zapytań, pełną paginację, weryfikację uprawnień i operacje SQLite. Inne repozytoria nie są przekazywane do v12.
- Jeden proces potomny Rust powstaje przy pierwszym zadaniu wybranego repozytorium. Obsługuje kolejne zadania, wskazując etapy od odczytu i decyzji po ponowną weryfikację, rezerwację, pojedynczy zapis, potwierdzenie i zakończenie. Korzysta z dotychczasowego policy::decide. Nie ma samodzielnej kolejki, ścieżki DB, adresu URL, interfejsu SQL ani klienta z poświadczeniami.
- Broker wiąże każdą operację z bieżącym klientem, numerem zgłoszenia, generacją i sprawdzonym stanem. Potomek nie wybiera odbiorcy, adresu, treści komentarza ani danych dostępowych. Otrzymuje zredukowane dane v10 bez treści komentarzy i tokenów. Broker sprawdza oryginalny skrót, autora oraz zgodność wyniku z historią. PR i komentarze FLOW nadal obsługuje kod Python process_pr_handoff. Reguły admission, smoke, wdrażania, promocji i archiwizacji nocnej pozostają w Pythonie.
- Zamknięta karta w archiwum bez niepewnego zapisu kończy zadanie. Otwarta wymaga powtórnego odczytu, rezerwacji, wyjęcia z archiwum i potwierdzenia tożsamości karty i projektu. Dopiero następna kolejka ustala status. Brak nowej karty powoduje oczekiwanie; utrata poprzednio znanej karty jest blokadą.
- Prywatna para gniazd bez nasłuchu. Limit wejścia 131072 bajty, odpowiedzi 1024 bajty, do 1024 komentarzy, do 14 wymian w jednej turze, 0,5 s na wymianę. Numer sekwencji i losowy identyfikator tury zapobiegają użyciu starej odpowiedzi. To nie jest limit czasu całej obsługi HTTP. Brak lub awaria programu przed rezerwacją odracza pracę o 30 s, bez przełączenia na drugi silnik. Po błędzie odczytu obowiązuje dotychczasowy mechanizm odroczeń. Nie obcinaj historii przekraczającej limit.

## Warunki wejścia i włączenie

1. Użyj zweryfikowanego źródła oraz zaufanego środowiska budowania. Sprawdź sumy i zastosowanie łatki na czystej kopii. Z katalogu decision wykonaj cargo fmt --check, cargo clippy --offline --locked --all-targets -- -D warnings, cargo test --offline --locked i cargo build --offline --locked --release. Cargo.lock pozostaje bez zmian. Nie kompiluj na serwerze docelowym. Osobno zatwierdź skrót ELF i zgodność ABI z hostem.
2. Sprawdź działanie wersji domyślnej oraz v10 bez aktywacji nowego trybu. Wykonaj próby laboratoryjne opisane w AGF-Lab-v12. Na środowisku kontrolowanym przez właściciela wymagaj autoryzacji zmiany, prywatnego lokalnego systemu plików z działającą blokadą, sprawdzonej kopii SQLite i procedury odtworzenia. Nie przywracaj starej kopii w celu ponowienia operacji. Wyklucz drugi host, drugie konto wykonawcze, inny plik blokady i równoległe narzędzia zapisujące.
3. Po planowym zatrzymaniu poprzedniego właściciela sprawdź zaległe zapisy, w tym wcześniejsze komentarze PR i operacje archiwum. Bez potwierdzenia ich skutków nie włączaj v12. Program odmówi przejęcia wcześniejszych niepewnych zmian statusu bez dziennika v12. Nie da się wykryć wszystkich dawnych operacji tylko na podstawie bazy.
4. Docelowa stała ścieżka zatwierdzonego programu to /opt/agent-github-flow-mvp/worker-v12/agf-decision-v1. Zalecane: właściciel root i tryb 0755 pliku oraz chronionych katalogów nadrzędnych, bez dowiązań, capabilities, dodatkowych praw zapisu i zrzutów pamięci. Sprawdź możliwość wykonania przez /proc/self/fd oraz limity usługi. Dziecko ma pusty zestaw zmiennych środowiska i nie dziedziczy deskryptorów bazy ani blokady. Działa z UID kontrolera: nie jest to izolacja przed złośliwym plikiem wykonywalnym. Jeżeli wymagana jest osobna granica uprawnień systemowych, wstrzymaj wdrożenie.
5. W istniejącej prywatnej konfiguracji dodaj **jedno** pole najwyższego poziomu: `"rust_worker_repository_id": 20`. Liczba 20 jest wyłącznie przykładem testowym. Właściciel sam wybiera dodatnie ID jednego już zarejestrowanego repozytorium z aktywną obsługą statusów. Usuń rust_decision_repository_id. Nie podawaj nazwy, listy, null, wartości logicznej, ścieżki ani polecenia. Nie zmieniaj daty przystąpienia ani listy autorów. Brak klucza v12 oznacza dotychczasowy tryb Python lub v10. Jednoczesny wybór v10 i v12 jest błędem.
6. Dopiero po akceptacji właściciela uruchom ten sam kontroler. Konfiguracja nie jest przeładowywana w locie. Potwierdź jedną blokadę i jeden proces potomny po pierwszej turze. Sprawdź powtórzenie zdarzenia, kolejny odczyt, brak dodatkowych zapisów oraz niezmienione zachowanie niewybranego repozytorium. Obserwuj opóźnienia kolejki, błędy, liczbę zapytań i stan zapisu. W razie odchyleń przerwij próbę.

## Odzyskiwanie bez ponownego wysłania

1. Zatrzymaj jedynego właściciela przez SIGTERM. Sprawdź wygaśnięcie procesów i żądań, zachowaj plik blokady i spójną kopię. Wszystkie czynności wykonuj na tym samym hoście i koncie usługi. Nie otwieraj bazy starszym programem i nie zmieniaj jej ręcznie.
2. Przy pierwszym wyborze repozytorium v12 zakłada native_ops i native_log, wyzwalacz ochronny i wersję bazy 12 w jednej transakcji. Baza v2 bez aktywacji nie jest konwertowana. Nie przejmujemy niepewnych zapisów starszych wersji. Dla historycznych v11 bez identyfikatora i wiarygodnego powiązania karty zatrzymaj migrację; nie kasuj znacznika.
3. Po restarcie z tym samym wyborem odczekaj co najmniej 120 s od uzbrojenia. Dopuszczalne są trzy automatyczne tury, z odstępami co najmniej 120 i 300 s, wydłużane przez limit API. Próba jest zapisana przed odczytem. Zabicie procesu jej nie zwraca. Inne gotowe pozycje nadal przechodzą przez FIFO. Nie przestawiaj zegara.
4. Dwie zgodne pełne obserwacje muszą potwierdzić projekt, kartę i skutek. Status wymaga niezmienionej intencji, komentarz FLOW jednego nowego nieedytowanego wpisu aplikacji, właściwej treści i zgodnych kandydatów PR, archiwum oczekiwanej flagi. Nocna archiwizacja wybranego repo wymaga zakończonej pozycji; przy ponownym otwarciu przywracanie przechodzi przez kolejkę. Nigdy nie powtarzaj mutacji na podstawie braku wpisu, upływu czasu lub błędu HTTP.
5. prepared oznacza brak prawa do wysyłki: jedna ponowna ocena tej generacji po zgodnym odczycie stanu wejściowego lub odrzucenie niewysłanej, zastąpionej intencji. sent oznacza możliwość wysłania, nawet przy awarii przed samym HTTP. Odczyt potwierdzający nie kończy nowszej generacji. Po rozstrzygnięciu kolejka ponownie ocenia aktualny stan.

## Kontrola operatora

Użyj środowiska usługi z katalogiem src na ścieżce modułów. K oznacza ścieżkę do chronionej konfiguracji, nie jej zawartość. Polecenia wymagają zatrzymanego kontrolera i wyłącznej blokady. Wynik inspekcji zachowaj prywatnie.

```sh
python3 -m agf.controller.service inspect-native "$K"
python3 -m agf.controller.service inspect-native "$K" --operation "$ID"
python3 -m agf.controller.service confirm-native "$K" --operation "$ID" --revision "$REV" --generation "$LIVE" --ticket "$NR"
python3 -m agf.controller.service inspect-native "$K" --operation "$ID"
```

Zapisz id, repo, num, kind, phase, attempt, revision, live i due (czas Unix). Używaj pola live, nie generation z chwili rezerwacji. Porównaj historię z niezależnym odczytem projektu, zgłoszenia i PR. Polecenie confirm-native dopuszcza tylko review=true po due, wymaga dodatniego numeru sprawy i tego samego repo. Zapisuje UID, numer sprawy i wyniki weryfikacji. Nie przyjmuje deklaracji sukcesu od człowieka i nie wykonuje mutacji GitHub. Po niezgodności, błędzie, zmianie generacji lub rewizji wykonaj ponowną inspekcję. W razie braku dowodu pozostaw blokadę; nie ma wymuszenia ani komendy „nie wykonano”. Także autentycznie niewykonane żądanie po uzbrojeniu może pozostać zablokowane bezterminowo. Po sukcesie uruchom ponownie tego samego właściciela, aby obsłużył oczekującą generację.

## Powrót do Pythona lub v10

1. Po zatrzymaniu usuń rust_worker_repository_id. Dla v10 przywróć zatwierdzony plik i rust_decision_repository_id. Pozostaw poprawiony kod i wersję bazy 12. Pozycje z rezerwacją pozostają wyłączone, inne są obsługiwane normalnie. Powrót do uzgadniania wymaga ponownego wybrania pierwotnego repo oraz obrazu v12.
2. Pełne cofnięcie kodu wymaga dodatkowo zatrzymania dopływu zdarzeń i skanów, opróżnienia całej kolejki, rozstrzygnięcia wszystkich zapisów, kopii bezpieczeństwa, kontroli błędów i zatrzymania procesu. Przy wyłączonym wyborze v12 wykonaj `python3 -m agf.controller.service downgrade-native "$K"`. Tylko sukces atomowo przywraca wersję 2; historia pozostaje. Ponowna aktywacja v12 znów zamyka bramkę. Odmowa oznacza pozostanie na poprawionym kodzie. Nie cofaj stanu przez przywrócenie starej kopii.
3. Dopiero po udanej kontroli i bez ponownego uruchomienia v12 wolno wrócić do starego kodu. Sprawdź właściciela, zaległe błędy, odbiór zdarzeń i kolejność pracy. Nie uruchamiaj równoległych narzędzi archiwizujących.

## Granice

Brak transakcji wspólnej z GitHub. Zgodne odczyty mogą być jednocześnie nieaktualne; potwierdzają stan, nie przyczynę. Możliwa zmiana między ostatnią weryfikacją i wysłaniem. Historia nie jest odporna na administratora bazy i wymaga monitorowania rozmiaru. Blokada recovered-input-regressed sygnalizuje powrót znanego wejścia, nie zgodę na ponowienie. Dla OPEN/done bez ID ponownego otwarcia następuje ponowny odczyt zamiast błędnego complete. Wyłącznie testy syntetyczne; brak wdrożenia i testów produkcyjnych.
