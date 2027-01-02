# Wersjonowany wykonawca wdrożeń AGF

Wykonawca obsługuje tylko AGF i cel `main`. Przygotowuje paczkę z pełnego
SHA squasha oraz ponownie sprawdza aktualną gałąź, wymagane CI i dokładny
zakres z rejestru przed przypięciem wydania. Korzysta z istniejącej atestacji
i pobierania git jako `agent-flow` z krótkotrwałym tokenem App do odczytu.
Nie uruchamia kodu kandydata jako root. Odrzuca ścieżki wychodzące poza
katalog wydania, dowiązania i inne specjalne wpisy archiwum.

## Rozłączenie przy restarcie

Restart kontrolera może zakończyć klienta przed wysłaniem odpowiedzi przez
niezależnego wykonawcę. Po potwierdzonym i zapisanym sukcesie operacji
`deploy` wykonawca zgłasza wtedy w dzienniku `deployment succeeded, client
disconnected` i kończy pracę kodem 0. Sam kod zakończenia nie potwierdza
wdrożenia. Sprawdź `status` tego samego żądania, pełny SHA procesu i gotowość.
Nie ponawiaj wdrożenia z powodu utraconej odpowiedzi. Błąd zapisu stanu,
nieudane wdrożenie i utrata odpowiedzi na `status` nie korzystają z tego wyjątku.
Aktywacja poprawki wymaga wydania niezależnego wykonawcy z poprawioną obsługą odpowiedzi w [module uruchomieniowym](../src/agf/deployment/release_runtime.py).

## Stały profil PostgreSQL

Podczas kontrolowanego przełączenia operator może włączyć zachowywanie
profilu przez wykonawcę. W chronionym pliku roota
`/etc/agf-controller-executor-postgres.json` zapisuje
`{"profile":"/etc/agent-github-flow-mvp/postgres-release.json"}`. Plik
tworzy po zweryfikowaniu migracji i przed odblokowaniem wykonawcy. Obecność
poświadczeń sama nie zmienia trybu. Wykonawca przypina ten sam profil
przy wdrożeniu i przy powrocie do wcześniejszego SHA. Przed zastosowaniem
tego trybu oba wydania muszą obsługiwać profil PostgreSQL, a interpreter
kontrolera musi mieć zainstalowany Psycopg 3.

Po operacyjnym powrocie do SQLite usuń selektor przed przywróceniem
standardowego przypięcia i ponownym uruchomieniem wykonawcy. Potwierdź
pełną tożsamość procesu oraz status bieżącego zlecenia.

## Jednorazowa aktywacja po odbiorze

1. Wybierz zrecenzowaną wersję zawierającą wersjonowanego wykonawcę i wspólny
   moduł [uruchomieniowy](../src/agf/deployment/release_runtime.py). Przy promocji wybiórczej potwierdź, że
   oba są w promowanej wersji. Zapisz kopię SQLite i aktualnego przypięcia.
   Sprawdź stan promocji i wdrożeń pod istniejącą blokadą AGF.
2. Po weryfikacji pełnego SHA zainstaluj cały katalog `src/` w osobnym,
   niezmiennym wydaniu pod `/opt/agf-controller-executor/releases/<SHA>/src`.
   Katalogi i zawartość mają należeć do roota bez zapisu dla grupy i innych.
   Wskaźnik `/opt/agf-controller-executor/current` ustaw na to wydanie.
   Kolejne wdrożenia kontrolera nie wymieniają kodu wykonawcy.
   Ścieżki poleceń systemd i skryptów pomocniczych w katalogu `src/`
   pozostają stałe. Implementacja i importy są w `src/agf/deployment/`.
3. Zainstaluj `deploy/agf-controller-executor-client` jako wykonywalny
   `/usr/local/libexec/agf-controller-executor-client`. Zainstaluj oba pliki
   systemd pod tą samą nazwą, wczytaj jednostki i uruchom gniazdo. Stan
   `/var/lib/agf-controller-executor` tworzy systemd dla roota.
4. Potwierdź, że pełny SHA procesu odpowiada przypięciu `60-release.conf`
   i ostatniemu udanemu `main` w rejestrze. Dla istniejącego wpisu
   `main-<SHA>` zapisz dokładny JSON jego `request` jako chroniony plik
   roota `/etc/agf-controller-executor-handover.json`. Wywołaj `status`
   z tym zleceniem przez nowe gniazdo i potwierdź odczyt po ponownym
   wywołaniu już bez pliku przekazania. Wpis bootstrap jest sprawdzany
   bez tego pliku. W ten sposób pierwszy cykliczny odczyt nie zmieni
   bieżącego udanego wdrożenia na stan nieuzgodniony.
5. Przy rozliczonych wcześniejszych próbach ustaw nowego klienta
   wyłącznie dla AGF w `deployment_executor`. Do powrotu zachowaj poprzednie
   sprawne wydanie i sprawdzoną kopię stanu wersjonowanego wykonawcy.
6. Po aktywacji potwierdź dwie kolejne rzeczywiste promocje, pełny SHA
   działającej usługi i kontrolowany powrót po błędzie. Dowody promocji,
   wydania i faktycznego procesu odczytaj osobno.

Przed zmianą przypięcia wykonawca zapisuje próbę w osobnym pliku dla SHA.
Po sukcesie zwraca wynik dla dokładnego zlecenia. Po błędzie startu
przywraca poprzednie przypięcie i sprawdza proces. Po utracie odpowiedzi
`status` może potwierdzić uruchomione wydanie albo przywrócony punkt
odniesienia po zapisanym rozpoczęciu rollbacku. Przy innym wyniku wymagana
jest weryfikacja operatora bez ponownego automatycznego restartu.
W szczególności zatrzymanie między zapisem zamiaru a przełączeniem
może pozostawić nieuzgodnioną próbę.

Restart rozlicza osobno przeładowanie systemd (60 s), restart jednostki
(120 s) i gotowość procesu (25 s). Te same limity obowiązują przy powrocie.
Dziennik zapisuje etap, wynik i czas. Limit jednostki 1350 s obejmuje pobranie
paczki, atestację, próbę startu oraz powrót. Gniazdo klienta czeka do 1370 s,
a dyspozytor AGF do 1400 s. Najpierw wdrażaj dyspozytor z nowym limitem,
potem przełączaj wykonawcę razem z jego jednostką i klientem.

Katalogi wydań pozostają dostępne do rollbacku. Przed usunięciem starego
wydania potwierdź przypięcie, aktywny proces i brak nierozliczonego wdrożenia.
Zachowaj bieżące i poprzednie zdrowe wydanie oraz wersję samego wykonawcy.
Powrót operacyjny wymaga wstrzymania promocji AGF, zatrzymania przyjmowania
nowych zleceń na gnieździe i uzgodnienia procesu, przypięcia i zapisów.
Samo cofnięcie kodu nie odtwarza SQLite.

## Automatyczne ponowienie smoke po dowodzie braku startu

`deployment_auto_retry_unstarted` domyślnie jest wyłączone. Opcja dotyczy
projektów z `deployment_smoke_only` i wykonawcą obsługującym `retry-status`.
Dla próby w `unknown` bez potwierdzonego wyniku kontroler może zaplanować
ponowienie wyłącznie po dokładnym `not-started`. W następnym cyklu zwykła
ścieżka ponownie sprawdza aktualny SHA i wymagane CI. Budżet jednej próby jest
w rejestrze SQLite, więc restart go nie odnawia. Drugi taki dowód wstrzymuje
automat dla tej próby i pozostawia operatorowi ścieżkę ręcznego wznowienia.
Przy braku dowodu kontroler nadal wymaga potwierdzonego wyniku.

### Nieaktualna próba smoke przerwana przed aktywacją

Prototyp `agf.deployment.stale_smoke.supersede_stale_smoke` służy wyłącznie
do rozliczenia nieaktualnego zlecenia smoke w stanie `unknown`.
Nie wywołuje wykonawcy i nie zapisuje sukcesu. W jednej transakcji zapisuje
historyczne żądanie, punkt odniesienia i dowód w `deployment_stale_smoke`,
po czym nadaje próbie stan `superseded`. Bieżące wydanie zachowuje
dotychczasowe potwierdzenie. Zwykła ścieżka wdrożenia nadal sprawdza aktualny
ref i CI oraz wymaga potwierdzenia procesu dla nowego zlecenia.

Interfejs wymaga prywatnej, integralnej kopii rejestru z tym samym żądaniem
i numerem próby, niezależnego odbioru oraz weryfikacji nowego SHA i CI.
Zaufany adapter projektu musi pod blokadą wykonawcy potwierdzić dokładne
żądanie, błąd przed nieodwracalnym etapem i bieżący, zdrowy proces na
poprzednim SHA. Musi też utrzymać blokadę aż do zatwierdzenia transakcji.
Wpis odwołuje się przez SHA-256 do zachowanych dowodów, a nie do treści
dostarczonej jako żądanie webhooka. Sam brak kwitu lub zdrowy proces nie
potwierdza historycznego braku aktywacji.

Testy używają syntetycznego adaptera. Przed każdym rzeczywistym użyciem
trzeba odebrać implementację adaptera i potwierdzić zakres wyłącznie smoke.
Dotyczy to również sposobu przypisania logów do dokładnej próby.

### Wznowienie bieżącego smoke po błędzie na początku przygotowania

`agf.deployment.stale_smoke.requeue_smoke_preparation_failure` obsługuje
wyłącznie dokładne zlecenie smoke w stanie `unknown`, które nadal odpowiada
aktualnemu refowi i CI. Wymaga integralnej kopii rejestru, niezależnego
odbioru i obserwatora projektu działającego pod jego blokadą. Obserwator
wiąże błąd z daną sekwencją i dowodzi, że przygotowanie nie zapisało stanu,
oraz potwierdza zdrowe poprzednie wydanie. Brak kwitu `retry-status`
sam w sobie niczego nie dowodzi.

Wpis `deployment_smoke_prepare_retry` zachowuje stary numer próby, dowód,
decyzję i nowy numer. W tej samej transakcji zlecenie wraca do `reserved`.
Operację można wykonać raz dla danego żądania. Następny przebieg kontrolera
weryfikuje ref i CI od nowa i zleca normalne przygotowanie oraz wdrożenie.
Wykonawca projektu sam pobiera artefakt i sprawdza jego prawa. Ręczne
wstępne publikowanie nie jest potrzebne.

Przed użyciem na wspólnym hoście wykonaj próbę izolowaną i potwierdź razem
z review, że kontroler nie podejmie nowego zlecenia przed zwolnieniem
blokady wykonawcy. Jeśli ref się zmieni, użyj odrębnej procedury rozliczenia
nieaktualnej próby. Ścieżka dotyczy wyłącznie smoke.

### Jednorazowe ponowienie zatwierdzone przez właściciela

Gdy wykonawca nie potrafi rozliczyć historycznej próby kodowej, można
udostępnić projektowi oddzielny, kontrolowany przez roota adapter
`deployment_operator_retry_guard`. Brak tej opcji wyłącza ścieżkę. Adapter
i konfigurację wdraża się osobno dla projektu. Adapter nie jest zwykłym
klientem wdrożenia.

- `operator-retry-proof` jest odczytowy i zwraca `request`, `status:
  code-only-repeatable`, `baseline` (pełny SHA poprzedniego, faktycznie
  działającego wydania) oraz `evidence` (SHA-256 dowodów). Dowody wiążą
  dokładne żądanie z potwierdzonym brakiem migracji, odtwarzalnym wydaniem
  powrotnym i brakiem operacji w toku. Ich niepełność ma zatrzymać próbę.
- `operator-retry-deploy` dostaje dokładne żądanie i ten sam obiekt
  `proof`. Przed pierwszym skutkiem ubocznym adapter musi pod blokadą
  wdrożenia ponownie atestować aktualne SHA, CI i zakres, porównać dowód
  oraz sprawdzić warunki runtime i tożsamość wersji powrotu.
  Ścieżka dotyczy tylko odwracalnego podmienienia kodu. Wynik i późniejszy
  odczyt statusu mają używać dotychczasowego protokołu potwierdzeń, wiążącego
  wynik z dokładnym żądaniem i faktycznie zaobserwowanym SHA.

Uprawniony operator najpierw robi prywatną kopię rejestru wdrożeń i sprawdza,
że zawiera dokładną próbę. Po niezależnym przeglądzie skutków, sprawdzeniu
rollbacku i zapisaniu zgody właściciela uruchamia jako konto kontrolera:

```sh
python3 -B src/deployment_operator_retry.py CONFIG REPOSITORY_ID ATTEMPT_ID \
  --approval 'https://github.com/OWNER/REPO/issues/N#issuecomment-ID' \
  --backup PRIVATE_LEDGER_COPY
```

Przy aktywnym profilu PostgreSQL dodaj do polecenia `--postgres-release`.
Wersjonowany wykonawca podaje pomocnikom ten sam tryb na podstawie
chronionego selektora roota.

Link jest odnośnikiem audytowym. Operator sprawdza tożsamość osoby
zatwierdzającej i treść decyzji. Polecenie sprawdza integralność kopii,
dokładne żądanie i sekwencję, a następnie zapisuje zgodę z wynikiem
historycznym `unknown`. Samo polecenie nie wysyła wdrożenia. Kontroler
najpierw szuka rzeczywistego potwierdzenia, potem sprawdza bieżącą gałąź,
CI, zakres i dowód projektu. W jednej transakcji zużywa zgodę i przełącza
próbę na `running`. Utrata odpowiedzi po wysłaniu pozostawia `unknown`
z zużytą zgodą. Awaria procesu po transakcji może pozostawić `running`;
dalszy odczyt statusu może ją rozliczyć bez ponowienia.

## Prawa do wydania i próba systemd

Wykonawca jako root przygotowuje paczkę poza aktywnym wydaniem. Dla ścieżki
`/opt/agent-github-flow-mvp/releases/main-<SHA>/src/mvp_service.py` każdy
katalog od `/` musi pozostawać pod kontrolą roota, bez dowiązań i bez prawa
zapisu grupy ani pozostałych użytkowników. Plik wejściowy musi być zwykłym
plikiem roota. Usługa `agent-flow` potrzebuje przejścia przez wszystkie
katalogi (x), odczytu plików (r) i listowania katalogów importowanych modułów
(r+x). Interpreter czyta skrypt, więc sam plik Python nie wymaga bitu x.
Stan, konfiguracja i poświadczenia pozostają osobno.

Na Mikrusie katalogi wydania mają `root:root 0755`, a skrypt wejściowy
`root:root 0644`. Próba dostępu do znanego pliku z konta usługi przeszła przy
0755 i 0701, a przy 0700 została odrzucona. Samo otwarcie znanego pliku
nie potwierdza możliwości listowania i importu. Zachowujemy 0755 i 0644
oraz umask 0022 wykonawcy. Nie rozszerzaj uprawnień katalogów prywatnych.

Reguła Sonara S2612 wskazuje normalizację trybu katalogów podczas instalacji.
W tym miejscu wykonawca przechodzi wyłącznie po drzewie wypakowanego kodu.
Po publikacji sprawdza właściciela, brak zapisu dla grupy i pozostałych oraz
typ każdego pliku. Test instalacji sprawdza tryb zagnieżdżonych katalogów,
zachowanie trybu pliku i brak zmiany w sąsiednim prywatnym katalogu.

[Próba wdrożenia](controller-deployment-pilot.md) startuje atrapę kontrolera
jako `agent-flow`, a klient i wykonawca działają jako root. Uruchom skrypt
bez argumentów z przejrzanego katalogu operatora. Argumenty są wewnętrzne.
Podproces przyjmuje wyłącznie rzeczywisty katalog bezpośrednio pod `/run`,
o nazwie `agf-deployment-rehearsal-` i ośmiu znakach z zakresu a–z, 0–9 lub
podkreślenia. Wymaga roota jako właściciela, podstawowej grupy usługi i trybu
0710. Rodzice muszą należeć do roota, bez zapisu dla grupy i pozostałych.
Usługa może przejść do znanych plików, bez listowania i zapisu w katalogu
próby. SQLite próby pozostaje prywatna. Klient korzysta z modułów obok skryptu.
Próba potwierdza UID procesu, ścieżkę wersji i powrót po nieudanym starcie
atrapy. Nie modyfikuje aktywnego przypięcia wydania produkcyjnego.

## Operator retry after a confirmed rollback (#1015)

`operator-retry-proof` and `operator-retry-deploy` run inside the existing
socket, `deploy.lock` and `target_request` validation. The proof exists only for
a root-owned receipt with status `failed`, the same request, a pinned baseline
that differs from the candidate and is observed ready. Absent, `running`,
`rollback` or already-retried receipts are not eligible. Deploy recomputes the
proof under the lock, re-attests after preparing the package, checks the
exact consumed decision in the ledger, rechecks the baseline and copies the original
receipt to `operator-retry-history/<sha>.failed.json` (exclusive create, at most
once per SHA), then marks the receipt `running` with a `retry` evidence field.
Readback: an unmarked `failed` receipt is the original failure; a marked
`running`/`rollback` receipt is an in-flight retry and requires reconciliation;
a marked `succeeded`/`failed` receipt is the proven new outcome.

Ledger: `deployment_operator_retry.previous_status` is `unknown` or `failed`.
A legacy unknown-only table is widened in the same transaction as the first
failed-route decision; existing rows are copied verbatim. The failed verdict is
kept in that used decision row and in the executor history file.

Activation dependency: these actions exist only in an executor release that
contains this change. The running executor is versioned and root-installed; it
must be upgraded through the reviewed release procedure before a real retry.
An older executor rejects the new actions (`Invalid action`), so the decision
cannot be consumed and nothing restarts. The controller also needs the updated
operator command and scheduler to authorize and consume a decision for a
failed attempt. When the live controller predates this change, plan and review
the activation of these components before retrying the pending commit.
The existing deployment deadlines still apply.
