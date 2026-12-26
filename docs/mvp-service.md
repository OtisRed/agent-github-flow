# Usługa MVP

Historia uruchomienia: `mvp_service.py` uruchomiono 4.11.2026 na Mikrusie dla jednego projektu. Jeden proces obsługuje lokalny serwer HTTP i workera; nginx kieruje HTTPS do właściwej ścieżki na `127.0.0.1`. Oddzielne tożsamości App i PAT, rzeczywisty webhook, zmianę statusu, checkpoint i odzyskanie po restarcie sprawdzono na jednej karcie. Nie jest to jeszcze dowód nocnego przebiegu ani gotowości kolejnych projektów. Bieżącą konfigurację projektów sprawdzaj w rejestrze kontrolera. [Profil wdrożenia](controller-deployment-profile.md) opisuje działające środowiska.

Katalog `deploy` zawiera jednostkę systemd z nieuprzywilejowanym kontem i regułę nginx dla istniejącej domeny; te elementy zostały zastosowane. GitHub App subskrybuje `issues` i `issue_comment`. Zdarzenia ze wszystkich repozytoriów instalacji docierają na serwer, lecz kontroler przyjmuje do obsługi wyłącznie projekty wpisane do prywatnej konfiguracji. Podpisane zdarzenia z pozostałych repozytoriów znanej instalacji są potwierdzane i pomijane; nieznana instalacja i błędny podpis są odrzucane. Powtórna dostawa może powodować kolejny odczyt, ale nie powinna zmieniać prawidłowego stanu.

Prywatna konfiguracja JSON znajduje się poza repozytorium, w pliku dostępnym wyłącznie użytkownikowi usługi. Zawiera identyfikatory App i instalacji, port lokalny, ścieżki do bazy oraz osobnych plików sekretu webhooka, klasycznego PAT Projectów i klucza `.pem`. Lista `projects` przypisuje identyfikator repozytorium, właściciela i nazwę repozytorium, właściciela i numer Projectu, stały czas podłączenia i identyfikatory zaufanych autorów. Nie zapisujemy wartości poświadczeń ani prywatnych mapowań w repozytorium i logach.

Jednorazowy instalator `scripts/setup-owner-credentials.ps1` jest uruchamiany przez właściciela we własnym terminalu: wybiera on plik `.pem` i wkleja PAT do ukrytego pola. Dane płyną do `scripts/install_owner_credentials.py` przez standardowe wejście SSH, bez argumentów i bez wypisywania. Instalator nie nadpisuje istniejących plików; niepewny wynik wymaga sprawdzenia, a nie automatycznej ponownej próby. Następnie `scripts/read_probe.py` może osobno sprawdzić wystawienie ograniczonego tokenu App i odczyt Projectu bez zmian w GitHubie.

Katalog bazy musi być prywatny, a pliki poświadczeń należeć do użytkownika usługi i nie być dostępne innym kontom. Baza powstaje tylko przez jawne `initialize` przed pierwszym użyciem; brak bazy podczas `run` jest błędem, a nie sygnałem do ponownego utworzenia. Przy starcie i nocą usługa przygotowuje jedną spójną lokalną kopię przez SQLite backup. Kopię przeniesiono także na komputer właściciela do folderu o ograniczonym dostępie; suma i integralność zostały sprawdzone. Na komputerze zarejestrowano regularny harmonogram i sprawdzono jego ręczne uruchomienie; rzeczywisty przebieg według harmonogramu oraz pełna procedura odtworzenia po utracie serwera pozostają do sprawdzenia. Proces trzyma blokadę związaną z tą samą ścieżką bazy, aby druga instancja nie rozpoczęła pracy. Nie uruchamiać drugiego kontrolera na innej kopii bazy.

Skrypt `scripts/backup-state-to-windows.ps1` przygotowuje kopię na komputerze właściciela: wymaga prywatnego folderu, dostępu SSH bez pytania o hasło i lokalnego Pythona z pakietu Codexa. Sprawdza świeżość źródła, sumę przed i po transferze, integralność i identyfikator schematu; stan zapisuje w `last-run.json` bez danych issue. Oprócz czasu pobrania podaje czas źródłowej kopii z Mikrusa, która powstaje przy starcie i w nocy, więc nie musi zawierać zmian z ostatnich godzin. Nie usuwa poprawnych kopii. Harmonogram uruchamia go o 03:30 i po zalogowaniu, z ograniczonym ponawianiem po błędzie; zależy od włączonego komputera, zalogowanego użytkownika i łączności. Samo istnienie pliku nie dowodzi gotowości pełnego odtworzenia po utracie serwera.

Przygotowana zmiana skryptu sprawdza przy tym samym uruchomieniu, czy poprzedni zapis wyniku nie ma co najmniej 48 godzin, a po udanej kopii odczytuje bieżący zagregowany stan kontrolera i znacznik nocnego skanu z ostatnich 48 godzin. Snapshot kopii powstaje przed skanem i sam nie dowodzi jego wyniku. Błąd kopii, niepotwierdzony wynik, brak niedawnego skanu, problem kontrolera albo kolejka nadal niepusta po drugim odczycie wyświetlają zbiorcze powiadomienie Windows, zapamiętywane w centrum powiadomień pod tożsamością zainstalowanego Terminala. Stały znacznik zastępuje wcześniejszy komunikat, nie mnożąc powiadomień przy ponowieniach. Gdy ta ścieżka jest niedostępna, skrypt próbuje pokazać ograniczone czasowo okno. `last-run.json` zachowuje odrębny wynik kopii, `controller_health` i komunikaty ostrzeżeń, bez prywatnych treści lub poświadczeń. Sam sygnał skanowania nie dowodzi naprawy konkretnej karty. Przy normalnym wyniku powiadomienie nie jest pokazywane. Uruchomienie i powiadomienie wymagają działającego harmonogramu oraz zalogowanego użytkownika; gdy komputer jest wyłączony lub zadanie w ogóle nie może wystartować, ostrzeżenie nie pojawi się w tym czasie. Po wznowieniu zadania sprawdzana jest poprzednia data. Zmiana nie jest dowodem wdrożenia, dopóki nie zostanie dostarczona i sprawdzona w działającym zadaniu Windows.

Ta sama kontrola po kopii sprawdza też ostatni wpis promocji dla każdego projektu, w którym jest ona włączona. Nierozwiązany błąd, blokada ochrony lub brak wpisu przez 48 godzin powoduje ostrzeżenie; stan `waiting` przy otwartym issue nie jest błędem. Nowa konfiguracja dostaje do 48 godzin na pierwszy wpis; zmiana pliku konfiguracji rozpoczyna ten okres ponownie. Odczyt przekazuje wyłącznie liczby zbiorcze. Brak błędu nie dowodzi, że doszło do scalenia; wynik promocji trzeba sprawdzać osobno.

Każda operacja SSH, SCP i weryfikacji SQLite ma limit 60 sekund. Jeśli proces go przekroczy, skrypt próbuje go zakończyć, zapisuje niepowodzenie i korzysta z dotychczasowego powiadomienia; szczegóły połączenia i poświadczenia nie trafiają do wyniku. To ogranicza skutki zaobserwowanego zawieszania, ale nie dowodzi usunięcia jego pierwotnej przyczyny. Jeśli sam PowerShell nie rozpocznie wykonywania skryptu, jego wewnętrzne limity i powiadomienie nie mogą zadziałać; pozostaje limit i ponawianie istniejącego zadania Windows.

Zadanie kopii ma oprócz codziennego terminu i logowania także wyzwalacz zdarzenia wybudzenia `Microsoft-Windows-Power-Troubleshooter`, Event ID 1, z opóźnieniem jednej minuty. Pozwala to podjąć próbę po wznowieniu komputera bez nowego zadania ani usługi. Po rzeczywistym wybudzeniu 6.11.2026 zadanie zakończyło się pomyślnie po upływie minuty; historia wyzwalaczy była wyłączona, więc bezpośredni powód uruchomienia nie jest potwierdzony. Jeśli użytkownik nie jest zalogowany albo zadanie w ogóle nie może się uruchomić, powiadomienie nie pojawi się w czasie tego zdarzenia.

Na potrzeby diagnozy zawieszeń skrypt dopisuje do `backup-phases.log` obok samego skryptu czas rozpoczęcia próby i nazwy kolejnych etapów, także przed sprawdzeniem katalogu kopii. Katalog skryptu powinien być dostępny wyłącznie użytkownikowi zadania, administratorom i systemowi. Kolejne próby nie usuwają śladu poprzednich. Dziennik nie zawiera argumentów, wyników poleceń, treści issue ani poświadczeń; jego zapis jest pomocniczy i nie może zatrzymać kopii. Brak wpisu dla danego uruchomienia nie ustala przyczyny: proces mógł nie rozpocząć wykonywania skryptu albo nie zapisać dziennika. Plik rośnie wraz z liczbą prób; nie jest osobnym mechanizmem powiadamiania. Starsze zapisy pierwszej wersji diagnostyki pozostają w katalogu kopii.

Przejście z bazy v1 na FIFO v2 wymaga zatrzymania usługi, sprawdzonej kopii i uruchomienia `mvp_service.py migrate-v1 <ścieżka-konfiguracji>` jako użytkownik usługi. Polecenie pobiera tę samą blokadę co worker, nie działa równolegle z usługą i nie migruje nieznanej wersji. Po migracji uruchomienie usługi wykonuje uzgodnienie z GitHubem; nie oznacza to, że każda dostawa utracona podczas postoju zostanie ponowiona przez GitHub. Zachowaj kopię v1 do bezpiecznego powrotu. Przed przełączeniem zaktualizuj wykonywaną przez harmonogram kopię skryptu Windows: wersja sprawdza integralność zarówno v1, jak i v2.

Klucz App służy do uzyskania krótkotrwałych tokenów ograniczonych do wybranego repozytorium i celu: odczyt statusu, przekazanie PR, admission, Dependabot lub promocja. PAT obsługuje osobisty Project. Ich wartości są w pamięci procesu i nie trafiają do logów. Instrukcja odzyskania i wymiany na żądanie jest w [credential-recovery.md](credential-recovery.md); nie potwierdza ona wykonanej wymiany produkcyjnej ani pełnego odtworzenia serwera.

W każdym Projectcie włączamy wbudowane GitHub `Auto-add to project` dla issue z właściwego repozytorium. GitHub dodaje karty nowych lub później aktualizowanych issue; istniejący backlog nie jest dodawany jednorazowo, choć starsze issue dołączą po kolejnych zmianach. Kontroler czeka na kartę zamiast żądać od PAT szerokiego dostępu do repozytoriów. Raz na projekt potrzebny jest ten setup; stopień jego automatyzacji pozostaje do sprawdzenia.

Przy starcie oraz raz na dobę w nocy usługa zbiera karty na tablicy i issue powstałe po dacie podłączenia. Niepowodzenie odczytu jest ponawiane, a oczekujące sygnały pozostają w SQLite. GitHub nie gwarantuje automatycznego ponawiania nieudanych webhooków; wymagane jest także wdrożenie monitoringu i sprawdzenie sposobu odzyskania po awarii. Nie można obiecać wykrycia komentarza, który powstał i zniknął, zanim system go zobaczył.

Skan zbiorczo rozpoznaje niezmienione od podłączenia, zamknięte karty już w `done`, jeśli kontroler nie ma dla nich zapisu. Pozostałe karty przechodzą zwykłą kontrolę; błąd lub niekompletne dane zbiorczego odczytu przywracają pełny skan. Zbieranie kandydatów odbywa się w odczytowym wątku, na osobnym kliencie GitHub, dzięki czemu nie blokuje jedynego workera statusów. Kandydaci skanu trafiają do kolejki pojedynczo, naprzemiennie z repozytoriów, których odczyt już się zakończył. Po trzech bieżących zdarzeniach kontroler daje pierwszeństwo gotowej pracy ze skanu. Gdy nie ma konkurencji, wykonuje dostępne zadania bez czekania. Po restarcie ponownie zbiera kandydatów pozostałych w pamięci.

Gdy GitHub potwierdzi wyczerpanie limitu potrzebnego do odczytu kart, kontroler wstrzymuje pobieranie pracy z kolejki i dokładanie kandydatów. Odbiornik nadal zapisuje webhooki. Rozpoczęty wcześniej odczyt w tle może się zakończyć. Transport pilnuje limitu w pamięci procesu, a zapisane terminy ponowień w SQLite obowiązują także po restarcie.

Co minutę pętla raportuje w dzienniku FLOW queue liczbę kart w SQLite (size), wiek najstarszej karty ze znaną datą w sekundach (oldest_known_seconds) oraz liczbę kart bez daty (unknown_age). Licznik obejmuje odroczenia i pomija kandydatów w pamięci. Przy unknown_age większym od zera rzeczywiste oczekiwanie może być dłuższe.

Po zebraniu kandydatów usługa zapisuje w dzienniku systemowym `FLOW scan: startup candidates queued` albo `FLOW scan: nightly candidates queued`. Ten wpis potwierdza wyłącznie zakończenie skanowania i dodanie kandydatów do kolejki, nie wykonanie wszystkich zmian: trzeba osobno sprawdzić kolejkę i błędy. Wpisy `FLOW attention` sygnalizują problemy bez ujawniania treści issue ani poświadczeń. Kategoria `issue-changed` oznacza wykrytą zmianę danych issue podczas odczytu i jest informacyjnym wpisem `FLOW retry`; pozostałe nieprawidłowe dane pozostają ostrzeżeniem `invalid-data`. W obu przypadkach zachowujemy dotychczasowe odroczenie i brak zapisu. Jeśli pierwszy odczyt kolejki podczas kopii nie jest pusty, monitoring sprawdza go ponownie po 15 sekundach i ostrzega, jeśli wtedy również nie jest pusta, także podczas wielokrotnych odroczeń. Może ostrzec o zwykłej pracy i działa tylko podczas uruchomienia backupu; nie mierzy wieku wpisu ani nie sygnalizuje zatrzymania zadania przed uruchomieniem skryptu.

Wpisy `FLOW scan: collection seconds=` pokazują czas zbierania kandydatów jednego projektu, a `FLOW worker: step started` i `FLOW worker: step seconds=` pozwalają odróżnić trwającą obsługę pojedynczej pracy od braku postępu. Nie zawierają identyfikatorów ani treści issue. Czasy nie pozwalają same ustalić przyczyny oczekiwania na zewnętrzne API.

Przygotowana archiwizacja jest domyślnie wyłączona i wymaga `archive_enabled: true` w prywatnej konfiguracji. Po nocnym uzgadnianiu zbiera kandydatów według jednej reguły: natywnie zamknięte issue w `done`, co najmniej 14 pełnych dób od zamknięcia. Nie rozróżnia powodów zamknięcia ani `handed-off`. Kolejne karty obsługuje pojedynczo wyłącznie wtedy, gdy nie ma gotowej pracy issue; przed zapisem dwa razy sprawdza rzeczywisty stan, a po nim wynik. Reopen lub ponowne zamknięcie w trakcie próby przywraca kartę i zleca zwykłe uzgodnienie. Niepewnych zapisów nie ponawia w ciemno; ponowny plan powstaje następnej nocy. Restart przerywa bieżący plan; następny bieg zbierze go na nowo. Ukończenie i błędy są zapisywane w dzienniku bez identyfikatorów kart. Zmieniona kopia skryptu Windows ostrzega o błędzie albo braku zakończonego biegu przez 48 godzin, bez nowej usługi; w trakcie pierwszych 48 godzin po konfiguracji brak biegu jeszcze nie alarmuje. Sam zapis tej instrukcji nie dowodzi włączenia ani wykonania rzeczywistego nocnego przebiegu.

Przy `FLOW attention: read-failed` dopisane są tylko zamknięte kategorie `stage` i `cause`: etap odczytu lub przygotowania PR oraz rodzaj błędu HTTP, sieci, czasu, danych albo `other`. Nie zawierają numeru Issue, adresu, odpowiedzi ani tekstu wyjątku. Kategoria pomaga rozpoznać następne wystąpienie, ale sama nie ustala jego przyczyny; po błędzie nadal obowiązuje istniejące opóźnienie i ponowne sprawdzenie.

Obecny algorytm porównuje tekst komentarza i jego czas aktualizacji. Jeśli treść zostanie zmieniona i przywrócona w granicach rozdzielczości czasu zwracanego przez API, bez zaobserwowania zmiany, historia takiej edycji może być niewidoczna. Rzeczywistą rozdzielczość i tę granicę trzeba uwzględnić w operacyjnej ocenie ryzyka.

## Ręczny podgląd i archiwizacja z dowodami

Na Mikrusie uruchom jako konto kontrolera `python3 src/archive_cards.py OtisRed/agent-github-flow` z katalogu sprawdzanego wydania. Domyślny tryb tylko odczytuje karty i podaje wynik dla każdej niearchiwizowanej karty zamkniętej od co najmniej 14 dni w `done`. Opcja `--issue NUMER` zawęża próbę do jednej karty. Wynik `eligible` oznacza, że na chwilę odczytu potwierdzono sprzątanie i promocję wszystkich powiązanych zmian albo ustalono, że zadanie nie miało zmian kodu. Przy brakującym lub niejednoznacznym dowodzie karta zostaje widoczna.

Po próbie odczytowej włącz `archive_require_evidence: true` tylko przy zweryfikowanym repozytorium w `projects`. Nocny skan użyje wtedy tego samego warunku, co ręczne `--issue NUMER --apply`. Ręczny zapis wymaga też globalnego `archive_enabled: true` i działającego status flow dla tej tablicy. Przy repozytoriach, w których nie włączono nowego warunku, obowiązuje dotychczasowa nocna reguła wieku i statusu. Przed włączeniem sprawdź dostępność dowodu promocji dla danego repozytorium.

Po przejściu repozytorium z promocji prefiksowej na wybiórczą można ustawić `archive_legacy_prefix_tip` na pełny SHA `main` sprzed pierwszej promocji wybiórczej. Kontroler sprawdzi, czy wskazany commit nadal jest w historii `main` i czy zawiera wszystkie powiązane scalenia z bieżącego cyklu issue. Z historycznej ścieżki skorzysta wyłącznie, gdy rejestr nie zawiera wpisu dla tego cyklu. Istniejący wpis nadal podlega pełnej weryfikacji squasha.

Dla pojedynczej historycznej promocji przez merge po tej granicy można dodać w konfiguracji danego projektu wpis z numerem issue, identyfikatorem zdarzenia zamknięcia, źródłowym PR, PR do `main` i pełnym SHA scalenia. Przykład dla AGF #269

```json
{"archive_historical_merges":[{"issue":269,"cycle":37368626532,"source_pr":270,"promotion_pr":271,"merge":"2f3361343f14a3c08c9b0fcd49f29efb3fc16082"}]}
```

W trybie wybiórczym kontroler użyje wpisu tylko przy braku zapisu w rejestrze dla tego cyklu. Sprawdza jeden PR źródłowy na `smoke`, scalenie po zamknięciu w tym samym repozytorium i obecność scalenia w historii `main`. Scalenie i pośredni commit muszą mieć tę samą bazę jako pierwszego rodzica. Drugim rodzicem scalenia musi być pośredni commit, a jego drugim rodzicem scalenie źródłowe. Wszystkie trzy drzewa muszą być identyczne. Nadal obowiązują potwierdzenie sprzątania i reguła komentarza promocji. Przed archiwizacją sprawdź wynik bez zapisu. Ponowne otwarcie i zamknięcie wymaga nowego dowodu.

Ręczny zapis i nocny skan współdzielą blokadę pojedynczej operacji archiwizacji. W razie niepewnej odpowiedzi sprawdź aktualny stan karty przed ponownym wywołaniem. Ponowne otwarcie issue wymaga dowodów z nowego cyklu po kolejnym zamknięciu.

Po ustawieniu `promotion_notice_since` dla wybiórczej promocji archiwizacja wymaga też dokładnego komentarza App dla cyklu i squasha, jeśli PR promocyjny został scalony w chwili aktywacji lub później. Starsze promocje, historyczny prefiks i sprawy bez zmian kodu przechodzą według swoich dotychczasowych dowodów.

## Dopisanie zaufanego autora

Istniejący projekt można rozszerzyć o zaufanego autora wyłącznie jawnym trybem helpera `register_project.py --plan --update --authors-only`, a następnie `--apply --update --authors-only` z aktualnym `expected_config_sha256`. Podaj pełną dotychczasową listę autorów w tej samej kolejności i dopisz nowe identyfikatory; usunięcie, zmiana kolejności oraz jednoczesna zmiana flag są odrzucane. Obowiązują te same blokady, walidacja, kopie i kontrola granicy co przy aktualizacji projektu. Przed zastosowaniem sprawdź tożsamość konta i rzeczywiste uprawnienia, ponieważ zmiana przyznaje autorowi zaufanie kontrolera. Sam plan nie potwierdza działania flow.

## Limity GitHub API

Potwierdzony limit przy zbiorczym odczycie kart `done` odracza skan tego projektu.
Kontroler zapisuje `FLOW scan: reconciliation-deferred`, nie dodaje listy kandydatów
z przerwanego odczytu i wraca do oczekującego skanu po zakończeniu odroczenia API.
Niepełna odpowiedź i zwykły błąd uprawnień zachowują pełną weryfikację kandydatów
i zapisują `FLOW scan: full-read-fallback` z kategorią przyczyny.

Kontroler zapisuje status 403 lub 429, typ poświadczenia oraz dostępne liczniki i czas resetu. Log nie zawiera tokenów, adresów żądań ani treści odpowiedzi. Zwykłe 403 pozostaje błędem odczytu. Odpowiedź potwierdzająca limit odkłada dalsze żądania w odpowiedniej puli do wskazanego terminu. Bez terminu odczekanie rośnie od minuty do 15 minut. Po odroczeniu tylko jedna równoczesna próba sprawdza dostępność puli. Wygenerowanie kolejnego tokenu instalacji nie zeruje odroczenia. Odroczenie transportu jest w pamięci procesu, a termin ponowienia danego odczytu trafia do istniejącej kolejki SQLite. Transport sam nie ponawia zapisów.

### Koszt ponownych odczytów workera

`FLOW background-rereads` grupuje ponowne odczyty w tle według repozytorium,
przyczyny i wyniku kroku. `reads` liczy wykonania oznaczonego odczytu,
`attempts` próby wysłania żądania, a `deferred` odroczenia zarejestrowane
przez transport. `elapsed_ms` to łączny czas tych odczytów z zegara
monotonicznego. Średnią można obliczyć jako `elapsed_ms / reads`.
Agregaty mają to samo okno raportowania co `FLOW background-steps`.
Nie zawierają numerów issue, treści zdarzeń ani czasów pojedynczej karty.
`FLOW checkpoint-reads` rozbija ten sam pomiar dla `verify-checkpoint` według
ścieżki i wyniku kroku. `timeline-match` potwierdza historię jedną stroną osi
czasu, `timeline-fallback` wykonuje po próbie osi czasu pełny odczyt, a
`full-direct` zaczyna od pełnej historii. `incomplete` oznacza przerwany odczyt,
a `unknown` brak etykiety ścieżki. Wiersze stanowią rozbicie istniejącego
agregatu i nie należy ich do niego dodawać.

- `verify-checkpoint` oraz `verify-status` rozróżniają drugi odczyt przy już
  zgodnym statusie od kontroli przed planowaną zmianą. `confirm-status`
  mierzy potwierdzenie podjętej zmiany.
- `verify-unarchive` i `confirm-unarchive` rozróżniają kontrole przed
  przywróceniem karty i po nim.
- `verify-handoff-issue` i `verify-handoff-prs` mierzą ponowne odczyty
  issue i zestawu PR-ów przed zamierzonym komentarzem.
- `stale-scan-hint` mierzy pełny odczyt po zmianie nagłówka w trakcie
  odczytu opartego na wskazówce skanu. Koszt rozpoczętego odczytu wstępnego
  pozostaje w licznikach całego kroku.

Czas obejmuje wykonanie oznaczonej operacji odczytu, w tym obsługę odpowiedzi.
Pierwsze odczyty, zapisy i oczekiwanie w kolejce należą do innych pomiarów.
Odczyt zakończony błędem nadal jest liczony, z końcowym wynikiem kroku.

Ponowna kontrola zgodnego checkpointu w tle może porównać komentarze i
ostatni reopen z jednej pełnej strony osi czasu. Przy innej historii,
brakujących danych lub dalszych stronach wraca do pełnego odczytu komentarzy
i zdarzeń. Kontrola nagłówka i tożsamości karty, odczyt statusu oraz ochrona
generacji zachowują dotychczasowe zasady. Potwierdzony limit nadal odracza krok.

### Status karty w osobistym Projekcie

GraphQL może zwrócić puste pole `Status` dla karty prywatnego issue, mimo że token `project` widzi kartę. Wtedy AGF odczytuje to pole przez REST, podając numeryczne ID powiązane z identyfikatorem GraphQL pola. Sprawdza projekt, kartę, powiązane issue i opcję. Puste pole w poprawnej odpowiedzi REST oznacza brak statusu. Niezgodność lub niekompletny odczyt blokuje dalszą zmianę statusu lub promocję. Mutacje i odczyty repozytorium pozostają na dotychczasowych poświadczeniach. Kontrola CI i potwierdzanie squasha nie zmieniają się.

### Koszt bezczynnego workera SQLite

Próba syntetyczna na tej samej pustej bazie z włączonym harmonogramem wykonała 120 sprawdzeń. W obu trybach zarejestrowano 120 połączeń i 120 zapytań wybierających. Bez rotacji mediana wyniosła 0,986 ms, z rotacją 1,429 ms; czas CPU całej serii wyniósł odpowiednio 125 i 141 ms. Dopisany element został zwrócony podczas następnego sprawdzenia. W produkcji pętla bez gotowej pracy czeka na kolejny obrót do 1 s; pomiar nie obejmuje czasu dostarczenia webhooka ani obciążenia Mikrusa. Ten wynik nie uzasadnia zmiany harmonogramu ani wprowadzania sygnału budzącego. Dowód w #855.
