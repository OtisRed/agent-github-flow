# Profil wydania PostgreSQL AGF dla pilota SEcosystem-Next

Profil #1082 dotyczy siedmiu workerów Rust. Ostatnim jest
`OtisRed/SEcosystem-Next` (ID `1519280514`). Kolejka tych repozytoriów
działa w dedykowanej bazie PostgreSQL. Pozostałe repozytoria Python
i rejestry kontrolera, w tym rejestr promocji, pozostają w SQLite.
Kontroler odbiera podpisane zdarzenia na istniejącym wejściu HTTP
i kieruje pracę po identyfikatorze repozytorium. Zachowuje dotychczasową
rotację zdarzeń i skanów między obiema kolejkami. Kopia SQLite zawiera
obie kolejki. Czytnik grantów Windows pyta właściwy backend na żywo,
sprawdzając zgodność generacji przed użyciem grantu.

## Przygotowanie

1. Z aktualnego drzewa wydania zbuduj binarkę Linux przez
   `cargo build --locked --release --features postgres-storage` w katalogu
   `decision`. Zapisz SHA drzewa i sumę binarki. Ten wariant ma stały
   endpoint GitHub. Próby z atrapą korzystają z wariantu `postgres-direct`.
   Sprawdź dostępność Psycopg 3 w interpreterze uruchamiającym kontroler
   (`python3 -c 'import psycopg'`). Na Ubuntu 24.04 odpowiada mu pakiet
   `python3-psycopg`. Kontroler utrzymuje odrębne połączenia dla przyjęcia
   webhooka i odczytów kolejki. Profil systemd używa `ProtectHome=tmpfs`,
   aby libpq mógł pominąć nieobecny domyślny certyfikat klienta. Certyfikat
   serwera jest weryfikowany przez wskazany plik CA.
2. Przygotuj oddzielną bazę `agf_queue_release_<cyfry>` na zweryfikowanym
   hoście PostgreSQL, z rolą migracji `<baza>_owner` i ograniczoną rolą
   `<baza>_worker`. W pustej bazie wykonaj
   `decision/src/direct/postgres-schema.sql` jako właściciel.
   Worker potrzebuje CONNECT do tej bazy, USAGE do schematu `agf_direct`,
   SELECT, INSERT, UPDATE, DELETE do tabel, USAGE i SELECT do sekwencji
   oraz EXECUTE dla `agf_direct.enqueue_live(bigint,bigint)`.
   Rola workera ma odrębną tożsamość bez uprawnień CREATE do bazy i schematu.
3. Przygotuj prywatny plik JSON profilu z kluczami `binary` i
   `worker_connection_path`, zawierającymi ścieżki bezwzględne.
   Plik połączenia workera zawiera `PGHOST`, `PGPORT`, `PGDATABASE`,
   `PGUSER`, `PGPASSWORD`, `PGSSLMODE` ustawione na `verify-full` i
   `PGSSLROOTCERT` prowadzące do zaufanego certyfikatu. Osobny plik
   migracji wskazuje tę samą bazę i certyfikat oraz rolę właściciela.
   Przechowuj oba pliki poza repozytorium i udostępniaj plik migracji
   wyłącznie na czas przygotowania. Pliki odczytuje się z uprawnieniami
   właściciela i bez dostępu grupy oraz innych.
4. Przygotuj kopię konfiguracji kontrolera. Zachowaj sześć przypisań
   Rust i dopisz ID SEcosystem-Next jako ostatnie
   `rust_direct_additional_repository_ids`. Dopilnuj, żeby webhook,
   admission, promocja, wykonawca wdrożeń i archiwizacja zachowały
   uzgodnione ustawienia. W smoke użyj syntetycznego webhooka i wyłącz
   integracje wykonawcze.
5. Po zatrzymaniu kontrolera i osuszeniu żądań w locie przygotuj nowy
   plik SQLite oraz import siedmiu repozytoriów do pustej bazy.
   Konfiguracja w tym poleceniu nadal wskazuje źródłową SQLite.

```sh
python3 -m agf.controller.service prepare-postgres-release \
  --postgres-release-profile /private/agf-release.json \
  --postgres-migration-connection /private/agf-migration.json \
  --sqlite-target /private/pilot.sqlite /private/pilot-source.json
```

Dopiero po potwierdzeniu rozłączenia poprzedniej instancji można uruchomić
kandydata przez `run --postgres-release-profile /private/agf-release.json`
z konfiguracją wskazującą nową SQLite. Zmiana konfiguracji produkcyjnej
i aktywacja wymagają decyzji właściciela. Przed aktywacją zainstaluj
wersję czytnika z tego wydania. Na potrzeby Windows zachowaj ustalone
ścieżki aktywnej SQLite i kopii. Umieść profil pod
`/etc/agent-github-flow-mvp/postgres-release.json`, a konfigurację pod
`/etc/agent-github-flow-mvp/config.json`. Uruchamiaj wersjonowany skrypt
`mvp_service.py` z argumentem `--postgres-release-profile` i odrębną
wartością ścieżki. Na czas pilota wstrzymaj automatyczne wdrożenia
samego kontrolera AGF. Standardowy wykonawca przypina polecenie startu
bez flagi pilota. Utrzymuj dostęp do oryginalnej konfiguracji i pliku
źródłowego.

## Powrót do SQLite

Zatrzymaj przyjmowanie nowych żądań z zachowaniem możliwości dostarczenia
ich ponownie. Poczekaj na zapis przyjętych dostaw i zwolnienie blokad
workerów. Użyj konfiguracji faktycznie wskazującej `pilot.sqlite` oraz
nowej ścieżki do pliku wynikowego.

```sh
python3 -m agf.controller.service rollback-postgres-release \
  --postgres-release-profile /private/agf-release.json \
  --sqlite-target /private/return.sqlite /private/pilot.json
```

Operacja zachowuje pracę przyjętą po zmianie, poświadczenia efektów,
archiwum operacji i boczne rejestry SQLite. Przy nierozliczonej operacji
Rust lub kwarantannie SEcosystem-Next powrót jest wstrzymany, ponieważ
poprzedni worker Python nie może przejąć takiej blokady. Zachowaj obie
bazy. Użyj `inspect-native` i po decyzji operatora `confirm-native` z tym
samym `--postgres-release-profile`, numerem sprawy, ID, rewizją i
generacją operacji. Potwierdzenie rozlicza efekt odczytem i nie ponawia
zapisów. Dopiero po zweryfikowanym odtworzeniu
przywróć poprzednią konfigurację sześciu workerów i wskaż w niej
`return.sqlite`.

Przed zamknięciem pilota sprawdź osuszenie kolejki, brak podwójnego
efektu oraz odczyt stanu po restarcie. Scenariusz odbioru z wydzieloną
bazą i danymi testowymi uruchamia `decision/postgres_release_check.py`.
