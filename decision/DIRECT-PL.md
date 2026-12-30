# AGF #1035 | v17: bezpośredni worker zgłoszeń

Status: próba laboratoryjna, domyślnie wyłączona. Wersja produkcyjna odniesienia to v10. Nie wdrożono zmiany. Podstawa: https://github.com/OtisRed/agent-github-flow/tree/019a205e66c2bddd208581e085d9b12bbdfc1b0c . Plik WORKER-PL.md opisuje wyłącznie przejściowy tryb v12, nie procedurę dla v17.

## Wybór profilu i migracja

Tryb direct jest wyłączony bez rust_direct_repository_id. Profil nie aktywuje repozytorium. Wpisy są wyłącznie na najwyższym poziomie prywatnego JSON. Zachowaj dotychczasową konfigurację App, jedyny webhook, projekty i ścieżki. Poniższe obiekty to fragmenty do scalenia, nie kompletne pliki. 20 to przykładowe ID; zastąp je ID jednego już aktywnego repo. Ścieżki to przykłady, nie polecenie tworzenia lub kopiowania pliku.

### strict: domyślny profil v16

```json
{
  "rust_direct_repository_id": 20,
  "rust_direct_credential_profile": "strict",
  "project_token_path": "/run/agf-private/project-token"
}
```

Pominięcie samego rust_direct_credential_profile oznacza strict. W tym profilu plik dyskowy oznacza STOP. Zachowaj istniejące bezpieczne dostarczenie bezpośrednio do RAM. Nie kopiuj pliku z dysku do pamięci w celu obejścia kontroli. Brak dowodu ochrony nie przełącza na standard.

### standard: jawna zgoda na istniejący plik lokalny

```json
{
  "rust_direct_repository_id": 20,
  "rust_direct_credential_profile": "standard",
  "project_token_path": "/etc/agent-github-flow-mvp/project-token"
}
```

Używaj tylko po zaakceptowaniu modelu zaufania usługi v10. Wskaż istniejący zwykły plik należący do efektywnego UID usługi, z dokładnym trybem 0600 i jednym odnośnikiem. Wymagane bezwzględne położenie, bez dowiązań ani elementów . lub .., katalogi należące do root albo UID usługi, bez zapisu grupy i innych. Wyjątek: nadrzędny katalog root ze sticky bit, nigdy bezpośredni rodzic. Używaj prywatnego katalogu usługi. Akceptowane typy systemu plików: ext, XFS, Btrfs, ZFS i F2FS. Nieznany typ, w tym overlay, sieciowy lub niejednoznaczny, oznacza odmowę. Operator potwierdza lokalność nośnika; typ systemu plików nie dowodzi pochodzenia urządzenia pod nim.

Obsługiwany klasyczny PAT ma prefiks ghp_ i dokładnie 36 znaków ASCII z zakresów A-Z, a-z lub 0-9. Opcjonalnie jeden LF lub CRLF, razem 40–42 bajty. Inne formaty, spacje, wartości wielowierszowe i niewłaściwe uprawnienia są odrzucane. Nie wyświetlaj tokenu. Nie umieszczaj go w JSON, środowisku, argumentach ani IPC.

Standard nie odczytuje /proc/swaps, nie wymaga mlockall ani dowodu cgroup. Dopuszcza LXCFS, nieznany stan oraz widoczny swap. MemorySwapMax=0 dla jednostki jest opcjonalnym dodatkowym zabezpieczeniem, nie warunkiem. Nie zmieniaj hosta. Standard nie zapewnia braku tekstu jawnego na dysku: istniejący plik, kopie zapasowe, migawki, pamięć wymiany i pamięć administratora pozostają ryzykiem. Proces wyłącza zrzuty rdzenia i dumpowalność przed odczytem. Nie tworzy nowej kopii plikowej. Tylko zaufany Python używa tokenu projektu.

### Kontrola przed zatrzymaniem lub zmianą bazy

Najpierw sprawdź sumy i zbuduj obrazy według kolejności poniżej. Ustaw K na ścieżkę konfiguracji, nie sekret. Z katalogu źródłowego ustaw `export PYTHONPATH="$PWD/src"`. Uruchom niezależny proces nowego kodu, z modułami src na ścieżce, tym samym UID, ograniczeniami usługi, przestrzeniami montowań i cgroup oraz planowaną prywatną konfiguracją K. Nie stosuj powłoki uprzywilejowanej ani innych limitów niż docelowe.

```sh
python3 -B -m agf.controller.service readiness-native "$K"
```

W strict polecenie sprawdza metadane i dostęp bez pobierania treści. W standard sprawdza dodatkowo ograniczony format zawartości, bez wyświetlania wartości. Wynik standard-local oznacza tylko profil standard. Nie otwiera SQLite, nie przejmuje blokady, nie uruchamia workera, nie wysyła żądań i nie steruje usługą. Zmienia tylko ochronę procesu kontrolnego. Kod różny od zera lub wynik z innego kontekstu oznacza STOP. Sukces dotyczy lokalnej ochrony w danej chwili, nie ważności tokenu, rezerwy pamięci pod obciążeniem ani praw GitHub. Start direct ponawia kontrolę i czyta token przed blokadą i zmianami bazy.

Dwa wyniki wyłącznie dla strict:

- kernel-no-swap: rzeczywisty procfs nie wykazuje swapu. Dopuszczalne tmpfs lub ramfs. Wymagaj niezmienności braku swapu przez cały czas życia danych. Zamaskowany lub podstawiony /proc/swaps, w tym emulacja LXCFS, nie stanowi dowodu.
- locked-domain: przy widocznym swapie wymagane są jednocześnie ramfs albo tmpfs z noswap w opcjach superbloku, rzeczywisty cgroup v2 typu domain, PID w bieżącej grupie, lokalne memory.swap.max równe dokładnie 0 i skuteczne mlockall dla obecnych i przyszłych mapowań. Test dotyka nową prywatną stronę i sprawdza Locked w smaps. Flaga w konfiguracji ani zerowe wykorzystanie swapu nie wystarczą. Brak dostępu do danych jądra, sam limit przodka, niezgodność przestrzeni nazw lub błąd blokowania oznaczają STOP. Nie wyłączaj swapu na hoście.
- Administrator musi zapewnić limit MEMLOCK i zapas pamięci na cały proces, biblioteki, wątki, TLS i szczyt skanu. Blokowanie przyszłych mapowań może powodować odmowę alokacji. Program nie przyznaje uprawnień, nie montuje ani nie zmienia cgroup. Dziecko nie dziedziczy mlockall, dlatego wymagane jest także ograniczenie domeny dla całego drzewa przy widocznym swapie. Nie migruj procesów ani nie zmieniaj montowań lub limitów. Wyklucz hibernację, debugowanie, zrzuty i migawki maszyny. Rozwiązanie nie chroni przed administratorem hosta ani hiperwizorem. Bez tych gwarancji nie włączaj pilota.

## Wymagana kolejność kompilacji

Pracuj na czystej podstawie z nałożoną tylko łatką v17. W laboratorium zbuduj najpierw obraz referencyjny v10 z osobnego czystego smoke i obraz kontrolny v16 w odrębnym katalogu. Dla kandydata w katalogu decision wykonaj kolejno:

```sh
cargo fmt --check
cargo clippy --locked --offline --all-targets -- -D warnings
cargo clippy --locked --offline --all-targets --features loopback-lab -- -D warnings
cargo test --locked --offline
cargo build --locked --offline --release --features loopback-lab
# Wyłącznie w laboratorium: zachowaj obraz testowy osobno przed kolejnym poleceniem.
cargo build --locked --offline --release
```

Oba warianty używają tej samej nazwy pliku, dlatego zwykła kompilacja musi być ostatnia. Nie kopiuj produktu loopback-lab do usługi. Po kompilacji produkcyjnej sprawdź smoke w kopii testowej zgodnie z decision/README.md lub lab/smoke.sh. Zmiana v17 dotyczy Pythona. Ścieżka worker-v16 i protokół issue-direct-v16 są celowo niezmienione. Nie zmieniono schematu ani formatu historii względem v16.

## Warunki aktywacji

1. Zastosuj kumulatywną łatkę tylko na czystej podstawie, nie na v12, v13, v14, v15 ani v16. Sprawdź sumy, Cargo.lock i wyniki prób offline. Buduj w zaufanym środowisku Linux: z katalogu decision wykonaj `cargo build --locked --offline --release`. Nie używaj opcji loopback-lab: kompiluje ona inny, tylko lokalny transport i zegar testowy. Zweryfikuj oddzielnie zgodność ABI, pochodzenie i sumę programu. Docelowa stała ścieżka to /opt/agent-github-flow-mvp/worker-v16/agf-decision-v1. Wymagaj prywatnego stanu na lokalnym systemie plików, chronionych katalogów, programu bez dodatkowych praw, np. root:root 0755, oraz wyłączonych zrzutów pamięci.
2. Zaplanuj okno wstrzymania zdarzeń i skanów. Opróżnij v10. Sprawdź statusy niepewne, zapisy FLOW i odłożone operacje, również te, których stara wersja nie potrafi jednoznacznie oznaczyć. Potwierdź ich wynik niezależnie. Nie rozpoczynaj próby z nierozstrzygniętymi zmianami. Zatrzymaj jedynego właściciela przez SIGTERM, poczekaj na zakończenie procesów i żądań, wykonaj spójną kopię oraz sprawdź odtwarzalność. Nie przywracaj starszego stanu w celu ponowienia operacji.
3. W prywatnej konfiguracji usuń rust_decision_repository_id i rust_worker_repository_id. Ustaw jeden klucz najwyższego poziomu `"rust_direct_repository_id": 20`, zastępując 20 rzeczywistym dodatnim ID już skonfigurowanego repozytorium. Wymagany jest aktywny status. Bez tego klucza worker direct nie startuje. Nie podawaj listy, nazwy, ścieżki programu ani URL. Nie zmieniaj webhooka, daty przystąpienia, zaufanych autorów, istniejącego App ani polityki promocji. Nie włączaj równoległego procesu zapisującego.
4. Pozostaw dotychczasowe archive_enabled i wymagania archive_require_evidence. Nocne planowanie stosuje ten sam limit wieku, stan closed/done, źródła dowodów i blokadę archiwum. W trybie direct nie następuje przejście na niezabezpieczoną mutację Pythona. Odrzucony dowód lub brak zgodności kart oznacza brak zgody na zapis.
5. Zapewnij prawidłowe uprawnienia poniżej. Przy braku wymaganej autoryzacji wstrzymaj aktywację i pozostań na v10. Nie instaluj drugiego webhooka, agenta ani oddzielnej bazy.

## Osobisty ProjectV2, a nie projekt organizacji

Dokumentacja GitHub rozróżnia właścicieli zasobu. Endpointy listy i szczegółów elementów projektu użytkownika oraz wykazu pól użytkownika wykluczają token instalacyjny GitHub App, token użytkownika GitHub App i fine-grained PAT. Ogólna dokumentacja GraphQL wymienia klasyczny token osobisty z zakresem read:project dla zapytań i project dla zapytań oraz mutacji. Nie wynika z niej automatyczny dostęp istniejącej instalacji do projektu użytkownika. Nie stosuj schematu FD 3 z v13.

- REST, sekcje user owned project: https://docs.github.com/en/rest/projects/items
- REST, List project fields for user: https://docs.github.com/en/rest/projects/fields
- GraphQL, Authentication: https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/using-the-api-to-manage-projects
- Uprawnienia instalacji: https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation

Kontroler nadal używa istniejącego GitHub App dla wybranego repozytorium. Proces Rust otrzymuje jedynie krótkotrwałe tokeny instalacji dla issues:read oraz, gdy wymagane, issues:write i pull_requests:read dla PR. Długotrwały token projektu nie trafia do Rust, IPC, argv, bazy, logu ani nowego pliku. Kod nie zapisuje i nie kopiuje tokenu do paczki. Obsługa osobistej tablicy wymaga wcześniejszego, legalnego dostępu użytkownika do tablicy i widoczności potrzebnych prywatnych zasobów. Zakres project nie ogranicza samodzielnie tokenu do jednej tablicy. Zgodności konta, faktycznych uprawnień, polityki organizacji i widoczności nie potwierdzono na żywo.

W strict wymagany jest project_token_path w RAM, bezwzględna ścieżka, bez dowiązań, właściciel UID usługi, 0400 lub 0600, jeden odnośnik, zwykły plik do 4096 bajtów. Dla standard obowiązują wyłącznie reguły pliku opisane wcześniej. Profil jest wspólny dla procesu i narzędzi archiwum. Błędna nazwa, zła wielkość liter, zduplikowany klucz, wartość inna niż tekst, ustawienie w projekcie lub sprzeczny wybór właściciela powodują odmowę. Nie ustawiaj drugiego trybu Rust równolegle. Nie uruchamiaj osobnej próby zapisu one_issue_probe dla chronionej bazy.

Broker wewnątrz kontrolera umie tylko odczytać powiązaną kartę oraz zatwierdzić jeden zapis statusu, archiwizacji lub wyjęcia. Nie przyjmuje dowolnego URL, SQL, zapytania GraphQL, danych autoryzacji ani treści komentarza. Sprawdza numer z bieżącej tury, dwa zgodne odczyty, identyfikator, rewizję, fazę sent, generację, typ, kartę i blokadę. Przed zapisem samodzielnie wykonuje jedno sprawdzenie SQLite tylko do odczytu. Nie zapisuje dziennika. Wykorzystuje istniejący adapter i stałe mutacje. Nie jest granicą bezpieczeństwa wobec złośliwego programu z UID i prawami zapisu usługi.

## Protokół i praca z bazą

- Do pierwszej kwarantanny zachowano schemat 14, identyfikatory v14 i sposób liczenia odcisków. Protokół procesu ma wersję 16 i komendę issue-direct-v16. Wymień kontroler i program razem, po zatrzymaniu poprzedniej pary. Nie podmieniaj procesu podczas aktywnego wywołania. Zastąpienie pliku bazy lub blokady w trakcie pracy wymaga zatrzymania i kontroli. Nie kasuj rezerwacji.
- Podpis, instalację i typ zdarzenia nadal sprawdza istniejący webhook. Dla wybranego repo przy wolnym kanale przekazuje tylko identyfikatory do komendy wake. Rust potwierdza dopiero po zatwierdzeniu generacji i kolejki. Gdy kanał jest zajęty, wyłącznie przed wysłaniem komendy i po sprawdzeniu właściciela, pozostaje normalna ścieżka przyjęcia zdarzenia w Pythonie. Nie wykonuje ona operacji na GitHub. Po błędzie komunikacji nie ma drugiej próby przyjęcia tym kanałem ani zastępczego zapisu. Sprawdź dostarczenie, ponowne uruchomienie i skan. Metryki tury nie obejmują osobnej komendy wake.
- W każdej turze broker wykonuje nowe odczyty. Skrót odpowiedzi na IPC oznacza identyczność kompletnie odczytanej karty z poprzednią w tej samej turze, nigdy zgodę na zapis. Obowiązują niezależne sprawdzenie dziennika i dokładnie jedna mutacja. Nieobsługiwane lub niejednoznaczne ramki HTTP, np. sprzeczne długości, powodują odmowę. Wymagane HTTP/1.1 z długością albo chunked, UTF-8 i bez kompresji treści.
- Po starcie kontrolera zwalniane są wolne strony sterty, jeżeli system udostępnia malloc_trim. Brak tej funkcji nie blokuje działania. Pamięć i CPU porównuj dla sumy procesów razem z doradcą uprawnień w Pythonie. Nie zakładaj wyniku pomiaru na innym hoście.

## Praca i obserwacja

- Rust otwiera istniejący plik w trybie odczytu/zapisu bez tworzenia zastępczej bazy. Po weryfikacji identyfikatora, granicy przystąpienia i dziennika wprowadza wersję 14 albo zachowuje wersję 16. Nie przejmuje niepełnych rezerwacji v11/v12/v13 ani cudzych aktywnych operacji. Blokada pliku kontrolera jest dziedziczona przez dziecko. Nie usuwaj pliku blokady. Po awarii rodzica sprawdź zakończenie osieroconego procesu, a nie tylko PID rodzica.
- Odczytowy kolektor Pythona działa w tle. Zachowano skan tablicy, state=all od daty przystąpienia, niezależną listę otwartych zgłoszeń, wyszukiwanie archiwalnych kart, sprawdzanie historycznych done, dowody startowe i rotację backlogu. Niekompletny skan pozostaje do ponowienia. Właściwe dodanie pozycji wybranego repo do SQLite wykonuje Rust. Webhook pozostaje w Pythonie. Rust bezpośrednio wybiera pozycję FIFO, czyta zgłoszenie, komentarze, zdarzenia, historię PR i wysyła komentarze. Tylko Rust zmienia dziennik v14 i potwierdza wykonanie. Projekt obsługuje lokalny broker.
- Po wyścigu z ponownym otwarciem przywrócenie karty następuje przez trwałą kolejkę, a nie kolejną mutację bez rezerwacji. Po potwierdzonej przeciwnej operacji archiwum nowy cykl może wykonać tę samą czynność. Sam nowy webhook nie odblokowuje niepewnego zapisu.
- W FLOW direct sprawdź osobne rust i broker: http, mutations, a dla Rust także sql_selects, sqlite_changes i pid. To próby i zmiany wierszy, nie liczba zatwierdzonych skutków. Osobno obserwuj skany, wiek kolejki, błędy autoryzacji i odroczenia. Zatrzymaj próbę, jeżeli konto nie widzi wymaganych pól lub widać stałe odroczenia.
- Zwykła kompilacja używa stałego https://api.github.com, TLS z kontrolą certyfikatów, bez dowolnych przekierowań i proxy. Osobne pule keep-alive dla App i projektu. Limit 10 s na żądanie, osobno po 128 wywołań i po 16 MB na turę dla Rust i brokera, do 8 MB na odpowiedź, nowe wywołania do 45 s. Rust: maks. 100 stron kolekcji REST po 100 rekordów, dodatkowo do 1024 komentarzy. Kolektor i plan archiwum: 1000 wywołań, 64 MB, do 300 s, limity stron adaptera. Nie skracaj historii przy przekroczeniu granic. Cooldown wybranego repo jest trwały; wspólne limity innych procesów nie są globalnie zsynchronizowane.

## Odzyskiwanie bez ponowienia w ciemno

1. Po utracie odpowiedzi zachowaj tę samą bazę, konfigurację i pojedynczego właściciela. Restartuj tylko z tym samym właścicielem i prawidłowym dostępem do projektu. Fazę prepared oddziela od sent transakcja przed wywołaniem HTTP. Tylko prepared dopuszcza jednokrotną ponowną ocenę niezmienionego planu lub porzucenie zastąpionej niewysłanej intencji. Wymagana jest ponowna pełna autoryzacja. Sent oznacza możliwość wykonania, także przy awarii tuż przed wysłaniem.
2. Pierwsza kontrola po co najmniej 120 s. Maksymalnie trzy automatyczne tury, z odstępami 120 i 300 s, z uwzględnieniem limitów API. Próba jest zapisana przed odczytem. Dwa zgodne odczyty muszą potwierdzić tożsamość i skutek: stan i nienaruszoną intencję, nowy nieedytowany wpis aplikacji o właściwej treści i zgodnych kandydatach PR albo właściwą flagę archiwum tej samej karty. Przy potwierdzonym statusie i zgodności bieżącej polityki oraz checkpointu można zakończyć tę samą generację w transakcji. W pozostałych przypadkach po rozstrzygnięciu pozycja wraca do kolejki. Brak skutku w odczycie nie jest dowodem niewykonania. Nowsza generacja nie zostaje zakończona przez potwierdzenie starszej.
3. Do kontroli ręcznej zatrzymaj kontroler i użyj tego samego konta oraz środowiska z src na ścieżce modułów. K oznacza ścieżkę prywatnej konfiguracji. Inspekcja używa blokady i metadanych SQLite, bez połączenia z GitHub. Weryfikacja confirm-native wymaga pozytywnej kontroli wybranego profilu i krótkich uprawnień App. Rust wykonuje odczyty przez te same kanały co zwykła tura, bez polecenia mutacji.

```sh
python3 -m agf.controller.service inspect-native "$K"
python3 -m agf.controller.service inspect-native "$K" --operation "$ID"
python3 -m agf.controller.service confirm-native "$K" --operation "$ID" --revision "$REV" --generation "$LIVE" --ticket "$NR"
python3 -m agf.controller.service inspect-native "$K" --operation "$ID"
```

Zapisz prywatnie repo, num, id, kind, phase, attempt, due, review, revision i live. Użyj aktualnego live, nie historycznego generation. Przy review=true po upływie due i niezależnej kontroli podaj dodatni numer sprawy. Kontrola zapisuje UID i numer sprawy, nie przyjmuje deklaracji wykonania. Po odmowie odczytaj ponownie stan. Przed kwarantanną maksymalnie trzy przyjęte próby operatora; po ich wyczerpaniu przerwij próbę i eskaluj do niezależnego przeglądu. Nie ma wymuszenia ani ręcznego potwierdzenia braku skutku. Bez dowodu pozostaw rezerwację, nawet bezterminowo. Nie używaj SQL do ręcznego odblokowania. Po sukcesie uruchom jedynego właściciela do ponownej oceny FIFO.

## Kwarantanna bez potwierdzenia i ponowienia

Stosuj dla status lub handoff (not-applied, pr-lost) po trzech automatycznych kontrolach, gdy phase=sent, review=true i minął due. To nie jest rozstrzygnięcie negatywne ani sukces. Po sprawdzeniu gotowości i uzgodnieniu przerwy zatrzymaj kontroler, sprawdź dziecko i blokadę, zachowaj spójną kopię, wykonaj inspect-native. Porównaj repo, num, id, rodzaj operacji, oryginalną generację, bieżące live, revision i odciski. Wymagany jest pierwotny wybór repo i dodatni numer sprawy. Kwarantanna wymaga lokalnej ochrony jak direct, ale nie wysyła HTTP.

```sh
python3 -B -m agf.controller.service quarantine-native "$K" --issue "$NUM" --operation "$ID" --revision "$REV" --generation "$LIVE" --ticket "$NR"
python3 -B -m agf.controller.service inspect-native "$K" --operation "$ID"
```

1. Sprawdź zdarzenie quarantine z UID, czasem, sprawą i live. Operacja jest nadal sent z tym samym ID, generacją i dowodami. Zmiana rewizji, audyt i podniesienie schematu do 16 są atomowe. Po awarii sprawdź historię. Od tej chwili wykluczone jest cofnięcie do niezmodyfikowanego v10 lub v15, także po późniejszej obserwacji.
2. Można wrócić do pracy v17 lub do polityki v10 na poprawionym kontrolerze. Nie odtwarzaj starej bazy. Zdarzenia i skany mogą podnosić live, nie usuwają intencji. Inne pozycje nadal pracują. Archiwizacja ręczna wybranego repo nie zastępuje workera. Archiwum po powrocie pomija chroniony klucz.
3. Po wiarygodnej późnej informacji przywróć konfigurację direct tego samego repo i zatrzymaj właściciela. Użyj świeżego inspect-native, potem confirm-native z aktualną rewizją, live i nowym numerem sprawy, innym od sprawy kwarantanny. Maksymalnie trzy dodatkowe próby w odstępach co najmniej 300 s po przyjętej próbie. Próba jest liczona przed HTTP, także przy awarii. Wymagane są dwie zgodne dodatnie obserwacje. Nie ma resetowania licznika. Po wyczerpaniu limitu stan pozostaje zablokowany do odrębnego przeglądu.
4. Po observed wróć do v17 i FIFO. Nie zakończono bieżącej generacji. Pozostaje trwała ochrona przed identycznym skutkiem na tej karcie, nawet kosztem odmowy przyszłej uzasadnionej zmiany o tym samym odcisku. Poprawiony fallback v10 pomija cały klucz repo/num również po observed. Oryginalne repo pozostaje przypisane do tej bazy direct. Nie ma polecenia zdjęcia ochrony.

## Opróżnienie i powrót

Dla poprawionego kontrolera z bazą 14 lub 16 i istniejącym plikiem w profilu standard użyj zamiast klucza direct:

```json
{
  "rust_decision_repository_id": 20,
  "rust_direct_credential_profile": "standard",
  "project_token_path": "/etc/agent-github-flow-mvp/project-token"
}
```

Usuń rust_direct_repository_id i rust_worker_repository_id. Nie usuwaj profilu standard przy pliku dyskowym: bez niego chroniona baza nadal wymaga strict. Wariant bez obu kluczy wyboru dopuszcza wyłącznie domyślny strict na chronionej bazie. Profil z wyborem v10 wolno uruchomić tylko na chronionej bazie; readiness-native nie otwiera bazy i nie potwierdza tej części. Dla zwykłych uczestników v10 sprzed pilota pozostaw konfigurację bez klucza profilu. Nie przełączaj profilu jako sposobu zdjęcia blokady. Przy zmianie profilu powtórz kontrolę przed restartem. Do odzyskiwania przywróć pierwotny wybór direct oraz zaakceptowany profil.

1. Zatrzymaj dopływ zdarzeń i skanów w kontrolowanym oknie. Pozwól zakończyć się trwającej turze i opróżnij kolejkę poza nierozstrzygniętymi blokadami (z nimi wolno wyłącznie zmienić konfigurację na poprawionym kodzie). Zatrzymaj usługę i sprawdź wygaśnięcie dziecka. Wykonaj inspekcję i zabezpiecz kopię bazy.
2. Powrót konfiguracyjny na poprawionym kodzie: usuń rust_direct_repository_id. Dla v10 przywróć rust_decision_repository_id i zatwierdzony obraz v10, dla Pythona nie ustawiaj żadnego klucza Rust. Rezerwacje pozostają chronione w bazie 14 lub 16. Odzyskiwanie wymaga ponownego wybrania pierwotnego repo w v17. Nie próbuj uruchamiać v12 ani v13 na bazie 14.
3. Tylko bez historii kwarantanny i bez schematu 16: przed przywróceniem niezmodyfikowanego kodu v10 wymagane jest pełne opróżnienie wszystkich repozytoriów i rozstrzygnięcie operacji. Przy zatrzymanym właścicielu i bez klucza direct/v12 wykonaj `python3 -m agf.controller.service downgrade-native "$K"`. Tylko powodzenie zmienia wersję na 2, zachowując historię. Odmowa oznacza pozostanie na poprawionym kodzie. Nie obniżaj wersji ręcznie, nie odtwarzaj starszej kolejki i nie uruchamiaj ponownie v17 między preflight a cofnięciem kodu.
4. Po powrocie sprawdź jedną blokadę, odbiór zdarzeń, brak drugiego zapisującego procesu oraz kontrolny odczyt stanu. Nie ma wspólnej transakcji GitHub i SQLite. Nawet zgodne odczyty mogą być przestarzałe. Dziennik wymaga ochrony i monitorowania rozmiaru.

## Pilot od czterech do sześciu projektów

Konfiguracja nadal wymaga głównego repozytorium i jawnej listy dodatkowych identyfikatorów. Dla 2–3 projektów pozostaje worker-v18, dla 4–6 zainstaluj przed zmianą konfiguracji binarkę release w /opt/agent-github-flow-mvp/worker-v19/agf-decision-v1. Odbierz powitanie v19 dla każdego projektu. Nie zmieniaj właścicieli w trakcie operacji. Po opróżnieniu kolejki i rozliczeniu native_ops można przywrócić poprzednią listę i v18. Nie cofaj bazy.

Komunikat archive-unconfirmed z cause=direct-waiting oznacza brak natychmiastowego potwierdzenia. Sprawdź native_ops i native_log. Nie zakładaj, że zapis nastąpił. Nie powtarzaj mutacji na podstawie samego ostrzeżenia.

Odczyt stanu wdrożenia ma limit 45 s po stronie klienta lub krótszy limit konfiguracji. Dyspozytor projektu ma 35 s na proces potomny, aby zostawić czas na start i zwrot odpowiedzi. Limity wdrożeń pozostają bez zmian.
