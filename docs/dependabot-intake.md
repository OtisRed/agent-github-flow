# Przyjmowanie zmian Dependabota

Kod rozpoznawania PR, dziennik i operacje intake są w pakiecie [agf.dependabot](../src/agf/dependabot/).

Opcjonalny `dependabot_enabled: true` w konfiguracji projektu włącza wspólną
obsługę PR autentycznego Dependabota w istniejącym procesie kontrolera. Wymaga
włączonego centralnego właściciela statusów i admission; domyślnie jest wyłączony.
Przed włączeniem należy wyłączyć dotychczasowego lokalnego wykonawcę, aby nie
tworzyli równolegle tego samego issue. Istniejące aktywne PR i issue zachowują
powiązania; rozpoznawany jest też wcześniejszy znacznik VSone.

Kontroler odszukuje istniejące issue albo tworzy jedno na podstawie wspólnego
kontraktu, przygotowuje draft do gałęzi `smoke` i dopisuje `Refs #...` bez
usuwania treści PR. Nowe issue przechodzi zwykły intake i rozpoczyna w
`needs-design`; sam Dependabot nie zatwierdza pracy ani nie przestawia statusów.
Do operacji repozytorium używany jest krótkotrwały token App ograniczony do
repozytorium oraz uprawnień issues, pull requests i contents (write). GitHub
wymaga dostępu do zapisu contents dla edycji PR; token może więc także zapisywać
kod w tym jednym repozytorium. Pozostałe profile tokenów są niezależne.

Przed próbą utworzenia issue zapisujemy zamiar w istniejącym SQLite. Po awarii
kontroler szuka znacznika w GitHubie; nie ponawia niepotwierdzonego utworzenia.
Jeśli przerwanie nastąpiło jeszcze przed wysłaniem żądania, może być potrzebna
interwencja: w dzienniku pojawi się `dependabot-creation-unconfirmed` wraz z ID
repozytorium i numerem PR. Nie usuwaj zapisu przed sprawdzeniem całej listy
issue i zatrzymaniem automatu. Kopia SQLite obejmuje także tę tabelę.

Opis PR jest odczytywany tuż przed zapisem, ale GitHub nie oferuje warunkowego
zapisu jego treści. Jednoczesna ręczna edycja w krótkim oknie między odczytem
a zapisem może zostać nadpisana. Po normalizacji kontroler sprawdza wynik.

## Koszt odczytu i normalizacji

W próbie #856 użyto rzeczywistego adaptera REST/GraphQL i podstawionego transportu paginującego 203 zgłoszenia w trzech stronach. Nowy PR wymagał 13 wywołań (4 odczyty PR, 6 stron issues, 1 utworzenie issue, 2 edycje GraphQL). Gotowy, już powiązany PR wymagał 5 odczytów (2 PR i 3 strony issues). Utracona odpowiedź przy tworzeniu to 5 wywołań pierwszej próby i 9 przy odzyskaniu, łącznie z normalizacją; wykonano jeden POST tworzący issue. Nie uwzględniono mintowania tokenu ani kosztu przeglądania PR przez harmonogram. Cały katalog jest potrzebny do rozstrzygania unikatowości znacznika, a ponowne odczyty PR przed i po zapisie sprawdzają aktualność i efekt zmiany. Przed zmianą kontraktu należy osobno udowodnić równoważność krótszej ścieżki.
