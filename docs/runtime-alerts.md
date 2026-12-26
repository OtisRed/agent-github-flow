# Alerty operacyjne

## Diagnostyka v2

Na tym samym gnieździe można włączyć po stronie nadawcy drugi komunikat po odbiorze numeru z v1. Odbiornik zachowuje limit 256 bajtów dla v1 i dopuszcza 512 dla v2. Uprawnienie UID musi obejmować podany kind. Numer musi być zapisany przez v1 w tym samym repozytorium i dla tego samego rodzaju alarmu. AGF sprawdza oznaczenie i stan zgłoszenia przed komentarzem. Nie tworzy zgłoszenia ani go nie zamyka przez v2.

Pola obowiązkowe to version 2, kind (shopping-publication, focus-write lub followup-write), issue, incident (32 małe znaki hex), reason z listy dla usługi i failures. Opcjonalne pola to reportAgeSeconds, lastSuccess w milisekundach UNIX i release (40 małych znaków hex). Poprawa ma reason ok i failures 0. Nadawca zachowuje ten sam identyfikator od alarmu do poprawy. Nie wysyła tekstu zadań.

SQLite rezerwuje po jednym wpisie dla alarmu i poprawy. Odpowiedzi recorded, duplicate i closed potwierdzają obsługę. Po utracie odpowiedzi GitHub kontroler szuka znacznika w komentarzach. Gdy nie potwierdzi zapisu, zwraca pending i wymaga wyjaśnienia przed ponownym zapisem. Nie kasuj rezerwacji przy niepewnym wyniku. Najpierw uruchom odbiornik, potem pilotaż Zakupów. Wyłączenie dodatkowego komunikatu pozostawia v1.

## Alarm podstawowy

Opcjonalna usługa na Linuksie przyjmuje przez gniazdo Unix jeden wiersz JSON zakończony znakiem nowej linii, np. `{"kind":"replication-lag"}`. Uwierzytelnia proces na podstawie UID zweryfikowanego przez jądro.

| Odpowiedź | Znaczenie i następny krok |
| --- | --- |
| `created` | GitHub potwierdził utworzenie zgłoszenia. Użyj numeru z pola `issue`. |
| `existing` | Usługa odnalazła zgłoszenie. Użyj zwróconego numeru i sprawdź stan w GitHubie. Po odzyskaniu wyniku wcześniejszej próby zgłoszenie może już być zamknięte. |
| `busy` | Inna instancja trzyma blokadę. Ponów żądanie przez gniazdo po krótkiej przerwie. |
| `pending` | Nadal brakuje potwierdzenia wcześniejszego zapisu. Kolejne żądanie przez gniazdo szuka zgłoszenia tej samej próby. Gdy stan się utrzymuje, sprawdź GitHuba przed ręcznym wznowieniem. |
| `denied` | UID lub rodzaj alertu nie ma przypisanej trasy. Sprawdź konfigurację wywołującej usługi i alertu. |
| `error` | Obsługa zgłoszenia zwróciła błąd. Sprawdź log jednostki alertów i stan w GitHubie. Przy niepewnym wyniku użyj gniazda do uzgodnienia próby, bez ręcznego tworzenia zgłoszenia. |

Administrator przypisuje osobny UID każdej usłudze, wskazuje jedno repozytorium docelowe i ustala rodzaje alertów. Tytuł i opis pochodzą z konfiguracji administratora. Moduł używa istniejącego GitHub App i pobiera token z uprawnieniem `Issues: write` dla jednego identyfikatora repozytorium. Zgłaszająca usługa potrzebuje dostępu do gniazda.

Plik tras ma być własnością użytkownika usługi AGF i mieć tryb `0600`. Przykładowa konfiguracja z fikcyjnymi danymi:

```json
{
  "services": [{
    "uid": 18001,
    "repository_id": 123456,
    "repository": "example/example",
    "alerts": {
      "replication-lag": {
        "title": "[Alert] Opóźnienie replikacji",
        "body": "Sprawdź metryki replikacji."
      }
    }
  }]
}
```

W istniejącym wdrożeniu AGF administrator przygotowuje plik tras, grupę gniazda i przyznaje dostęp wyłącznie zgłaszającym usługom. Po weryfikacji wpisów instaluje oraz aktywuje jednostkę `agent-github-flow-alerts.socket` wraz z obsługującą ją jednostką szablonową. Usługa tworzy stan w katalogu wskazanym przez `StateDirectory`. Przy przeniesieniu alertu ze starszego nadajnika można wpisać jego stały komentarz HTML jako `legacy_marker`, aby przejąć otwarte zgłoszenie.

Usługa zapamiętuje próbę przed wysłaniem zapisu do GitHuba. Po utracie odpowiedzi ponowienie szuka zgłoszenia oznaczonego identyfikatorem tej próby, również wśród zamkniętych. Gdy status `pending` się utrzymuje, operator weryfikuje repozytorium i stan GitHuba. Wznowienie zapisu po potwierdzeniu, że żądanie nie utworzyło zgłoszenia, wymaga wyłączenia gniazda, zakończenia aktywnych instancji i usunięcia wyłącznie właściwego oczekującego wpisu z kopią stanu do odzyskania. Zgłoszenie zamyka właściciel.

### Wczesne wykrywanie zaległości sprzątania (tylko AGF)

Uruchom jako agent-flow z katalogu zweryfikowanego wydania polecenie
`python3 -B src/cleanup_report.py`. Bez flagi publikacji raport tylko czyta.
Pole cards liczy aktywne karty done zamkniętych issue. Reads liczy zapytania
do GitHuba o tablicę i dowody, bez wydania tokenu oraz obsługi alertu.
Po 3 pełnych dobach od zamknięcia pending zawiera numer, powód, cykl
i informację o przekroczeniu progu 7 dób. To kontrola potwierdzeń,
a pełny warunek promocji i archiwizacji pozostaje po 14 dniach.

Po akceptacji sprawdź wersję i zachowaj wydanie przed retencją.
Administrator wskazuje je przez dowiązanie katalogowe
`/opt/agent-github-flow-mvp/cleanup-report`. Aktualizuj ten wskaźnik
po przetestowaniu kolejnej wersji diagnostyki. Zainstaluj
`deploy/agf-cleanup-report.service` i `deploy/agf-cleanup-report.timer`
w /etc/systemd/system, wykonaj systemctl daemon-reload, następnie
`systemctl enable --now agf-cleanup-report.timer`. Timer uruchamia
`--publish` codziennie o 06:30 czasu Warszawy z przesunięciem do 5 minut.
Sprawdzaj `journalctl -u agf-cleanup-report.service`. Wycofanie przez
`systemctl disable --now agf-cleanup-report.timer` i odczekanie na koniec
bieżącej próby. Zachowaj cleanup-report.sqlite obok bazy kontrolera.

Nocny raport zapisuje w tej bazie wyniki ukończonych kart. Przy następnym
przebiegu wykorzystuje dane z tego samego cyklu, o ile identyfikatory i czasy
aktualizacji się zgadzają i wynik ma mniej niż sześć dni. Przed zapisem alertu
powtarza odczyt tablicy. Gdy budżet 200 odczytów się wyczerpie, tablica się
zmieni albo zabraknie metadanych, zachowuje dotychczasową listę do kolejnej
próby. Nie odtwarza poprzedniej listy po utracie odpowiedzi. Kolejna próba
wylicza bieżący wynik, a istniejący komentarz o tej treści potwierdza zapis.
Karta, której sprawdzenie samo przekracza budżet, wymaga osobnego rozpoznania.

Od 7 dni App publikuje jedno zbiorcze zgłoszenie i dopisuje tylko zmiany
listy oraz ustąpienie zaległości. Zamknięcie pozostaje decyzją właściciela.
Po ponownym otwarciu zadania jego dawny cykl nie obciąża raportu.
Błąd odczytu lub przekroczenie limitu 200 odczytów przerywa skan przed
publikacją. Nie usuwaj rezerwacji przy niepewnym zapisie. Przed ponowieniem
sprawdź zgłoszenie i wynik następnego przebiegu.
