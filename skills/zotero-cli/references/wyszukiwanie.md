# Wyszukiwanie i odczyt

W Windows wynik CLI przekazywany potokiem może używać lokalnej strony kodowej zamiast UTF-8. Przy odbiorze JSON w Pythonie ustaw `PYTHONUTF8=1` i `PYTHONIOENCODING=utf-8` w środowisku procesu potomnego i dekoduj jego wyjście jako UTF-8; nie zmieniaj trwale ustawień systemu. Sprawdź, czy polskie znaki są poprawne przed dalszym użyciem danych.

- `zotero-cli --json get libraries` oraz `get collections` pomagają ustalić bibliotekę, hierarchię i klucze. `search --help` opisuje tryby, zakresy i szczegółowość wyniku.
- `zotero-cli --json search "tytuł lub autor"` wyszukuje pozycje. Przy dopasowaniu po tytule porównaj autora, rok, wydanie i DOI, jeśli są dostępne.
- W przypadku DOI zwykłe wyszukiwanie z pustym wynikiem nie dowodzi braku pozycji. Użyj `search --mode advanced` z warunkiem JSON `field: DOI`, `operation: is` i `value` z DOI przekazanym jako pojedynczy argument albo wyszukaj zweryfikowany tytuł i porównaj DOI w metadanych.
- `get metadata KLUCZ` odczytuje rekord; `get children KLUCZ` jego załączniki i notatki. `get collection-items KLUCZ --limit 100 --offset 0` odczytuje kolekcję; dla większych zbiorów uwzględnij paginację i komplet wyników.
- `search --mode notes` wyszukuje notatki; `notes list --help` opisuje ich odczyt. Weryfikuj tożsamość notatki i bibliotekę, gdy wynik jest niejednoznaczny.
- `export --help` opisuje eksport cytowań i BibTeX. Klucz pozycji Zotero nie jest tym samym co klucz cytowania.
