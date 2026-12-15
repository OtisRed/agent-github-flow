# Retencja wydań aplikacji

Po potwierdzeniu pełnego SHA przez produkcyjny `/healthz` wykonawca zachowuje działające wydanie i dwa ostatnie odrębne wydania, które przeszły tę samą kontrolę. Próby zakończone błędem nie przesuwają historii. Dodatkowo pozostają wydania przypięte do zweryfikowanego planu powrotu po zmianie schematu oraz pliki nadal używane przez procesy. Oczekujące przełączenie blokuje sprzątanie.

[Wspólny helper](../scripts/release_retention.py) uruchamia operator z wersjonowanej, sprawdzonej paczki pod blokadą wykonawcy. Domyślnie zapisuje historię i wypisuje plan bez usuwania. `--inspect` działa bez zapisu. Na istniejącym serwerze historię można zainicjalizować przez `--seed`, podając dwa poprzednie SHA potwierdzone w dzienniku wdrożeń, od najnowszego. Przed włączeniem usuwania sprawdź aktywny SHA, oba punkty powrotu i listę kandydatów w trybie odczytowym. Root tworzy w katalogu aplikacji plik `.release-retention-enable` po zaakceptowaniu próby. Usunięcie tego znacznika wraca do trybu planowania.

Automat usuwa jedynie wydania zarejestrowane przez wykonawcę po utworzeniu i udanej aktywacji. Starsze katalogi oraz ręczne archiwa podlegają osobnemu sprawdzeniu. Jeżeli nie ma dwóch sprawdzonych punktów powrotu, automat zachowuje wszystkie kopie. Znane SHA wymagane do powrotu po zmianie bazy operator dopisuje do `retention-pins.json` jako tablicę wartości SHA. Po odebraniu migracji operator rozlicza wpisy i zdejmuje zbędne przypięcia. Kopie baz, media, snapshoty i dane aplikacji mają własne zasady retencji.

Błąd sprzątania trafia do dziennika wykonawcy. Wdrożenie pozostaje rozliczone według wyniku kontroli aktywnego wydania.


Zatwierdzona migracja Dydaktyki rejestruje automatyczne przypięcie poprzedniego SHA w polu `schema_pins` pliku `.release-retention.json`. Operator rozlicza ten wpis pod blokadą wykonawcy po zabezpieczeniu planu powrotu. Wydania przygotowane ręcznie zachowują się do osobnego rozliczenia.


## Rejestr kandydatów i blokady migracyjne

Pod tą samą blokadą co wdrożenie zarejestruj katalog tymczasowy przed jego atomowym przeniesieniem do katalogu docelowego. Użyj helpera z \`--active AKTYWNY_SHA --candidate SHA --staging ABSOLUTNA_ŚCIEŻKA\`. Ustaw \`RELEASE_COMMIT\` w katalogu tymczasowym przed wywołaniem. Rejestr zapamiętuje urządzenie i inode, dzięki czemu wznowienie nie musi ponownie rejestrować przeniesionego katalogu. Zapisany stan awarii przekazujesz przez \`--candidate SHA --failure probe-failed|activation-failed|superseded\`. Flaga \`--settled-main\` należy do wywołania po zweryfikowaniu, że aktywne wydanie jest bieżącym main. Oznacza starszych oczekujących kandydatów jako zastąpionych. Wznowienie nie uznaje dowolnego niezarządzanego katalogu za własny.

Po zaakceptowanej migracji użyj \`--pin-previous SHA --transition DRZEWO_PRZED DRZEWO_PO\`. Starsze blokady odczytują się z opisem \`legacy-schema-pin\`. Tryb \`--inspect\` pokazuje stan przygotowanych wydań, szczegóły blokad i pliki spoza rejestru wraz z rozmiarem oraz przyczyną pominięcia. Pliki i katalogi niezarządzane pozostają poza planem usuwania.

Operator zwalnia przypięcie po odtworzeniu aktualnej kopii i próbie obu punktów rollbacku. Prywatny plik dowodu zawiera dokładnie \`pin\`, \`active\`, \`rollback\` (dwa aktualne SHA w kolejności z raportu), \`backup_verified_at\`, \`rollback_tested_at\` (czasy ISO ze strefą) oraz \`evidence\` z odnośnikiem do wyniku. Najpierw uruchom helper z \`--unpin SHA --evidence PLIK --inspect\`. To jest odczyt planu, także przy włączonym sprzątaniu. Powtórzenie bez \`--inspect\` zmienia rejestr, a samo usuwanie następuje w kolejnym zwykłym, zweryfikowanym przebiegu retencji. Operator odpowiada za dowody, a helper sprawdza ich powiązanie z aktualnym SHA i zestawem rollbacku.
