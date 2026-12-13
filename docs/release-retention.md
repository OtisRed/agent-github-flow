# Retencja wydań aplikacji

Po potwierdzeniu pełnego SHA przez produkcyjny `/healthz` wykonawca zachowuje działające wydanie i dwa ostatnie odrębne wydania, które przeszły tę samą kontrolę. Próby zakończone błędem nie przesuwają historii. Dodatkowo pozostają wydania przypięte do zweryfikowanego planu powrotu po zmianie schematu oraz pliki nadal używane przez procesy. Oczekujące przełączenie blokuje sprzątanie.

[Wspólny helper](../scripts/release_retention.py) uruchamia operator z wersjonowanej, sprawdzonej paczki pod blokadą wykonawcy. Domyślnie zapisuje historię i wypisuje plan bez usuwania. `--inspect` działa bez zapisu. Na istniejącym serwerze historię można zainicjalizować przez `--seed`, podając dwa poprzednie SHA potwierdzone w dzienniku wdrożeń, od najnowszego. Przed włączeniem usuwania sprawdź aktywny SHA, oba punkty powrotu i listę kandydatów w trybie odczytowym. Root tworzy w katalogu aplikacji plik `.release-retention-enable` po zaakceptowaniu próby. Usunięcie tego znacznika wraca do trybu planowania.

Automat usuwa jedynie wydania zarejestrowane przez wykonawcę po utworzeniu i udanej aktywacji. Starsze katalogi oraz ręczne archiwa podlegają osobnemu sprawdzeniu. Jeżeli nie ma dwóch sprawdzonych punktów powrotu, automat zachowuje wszystkie kopie. Znane SHA wymagane do powrotu po zmianie bazy operator dopisuje do `retention-pins.json` jako tablicę wartości SHA. Po odebraniu migracji operator rozlicza wpisy i zdejmuje zbędne przypięcia. Kopie baz, media, snapshoty i dane aplikacji mają własne zasady retencji.

Błąd sprzątania trafia do dziennika wykonawcy. Wdrożenie pozostaje rozliczone według wyniku kontroli aktywnego wydania.


Zatwierdzona migracja Dydaktyki rejestruje automatyczne przypięcie poprzedniego SHA w polu `schema_pins` pliku `.release-retention.json`. Operator rozlicza ten wpis pod blokadą wykonawcy po zabezpieczeniu planu powrotu. Wydania przygotowane ręcznie zachowują się do osobnego rozliczenia.

