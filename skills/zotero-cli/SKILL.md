---
name: zotero-cli
description: "Pracuj z lokalną biblioteką Zotero przez zotero-cli: wyszukuj i weryfikuj pozycje, poprawiaj metadane, zarządzaj kolekcjami oraz sprawdzaj załączniki i duplikaty. Używaj, gdy zadanie dotyczy biblioteki Zotero lub jej rekordów."
---

# Zotero przez CLI

Najpierw sprawdź `zotero-cli --help` i pomoc konkretnej komendy; możliwości mogą się zmienić. Preferuj CLI przy pracy z biblioteką, także przy zmianach, zamiast przejmować okno Zotero. Na Windows polecenie jest zwykle dostępne jako `zotero-cli`. Nie wypisuj kluczy API ani pełnej konfiguracji zawierającej dane dostępowe.

Przed pracą sprawdź, czy aplikacja Zotero jest uruchomiona (w Windows: `Get-Process -Name zotero -ErrorAction SilentlyContinue`). Jeśli jest zamknięta, uruchom ją, gdy jest potrzebna do lokalnej usługi lub zapisu, i sprawdź gotowość usługi; sam proces nie dowodzi jej gotowości. Odczyt lokalnej bazy może działać także bez uruchomionej aplikacji.

## Rozpoznanie i odczyt

- `zotero-cli --json get libraries` i `zotero-cli --json get collections` pokazują dostępne biblioteki i kolekcje. Potwierdź właściwą bibliotekę, hierarchię oraz klucze; nazwy mogą się powtarzać.
- `zotero-cli --json search "tytuł lub autor"` wyszukuje pozycje; `search --help` opisuje m.in. `--collection`, `--mode`, `--all-libraries` i `--detail`.
- `zotero-cli --json get collection-items KLUCZ --limit 100 --offset 0` odczytuje kolekcję. Przy większych zbiorach sprawdź paginację i komplet wyników. `get metadata KLUCZ` daje rekord, a `get children KLUCZ` — załączniki i notatki.
- Dla plików użyj `path`, `get fulltext` lub `read --find` / `read --start-page` stosownie do zadania. Ścieżkę zweryfikuj na dysku; po przeniesieniu folderu powiązany plik może mieć nieaktualną ścieżkę. Nie zakładaj, że pełny tekst jest dostępny tylko dlatego, że istnieje rekord.
- `export --help` opisuje eksport APA, cytowań i BibTeX. Odróżniaj klucz pozycji Zotero od klucza cytowania/BibTeX.

## Zmiany w istniejących rekordach

Zapisuj tylko zmiany wynikające z polecenia użytkownika. Najpierw odczytaj aktualny rekord i sprawdź tożsamość pozycji; metadane bibliograficzne porównuj z wydawcą, rejestrem DOI albo samą publikacją. Nie nadpisuj cennych pól niepewnymi danymi. Po zapisie odczytaj rekord ponownie i sprawdź zmienione pola oraz istotne niezmienione relacje, tagi i kolekcje. Gdy użytkownik równolegle edytuje bibliotekę, odśwież dane przed zapisem i nie nadpisuj jego zmian.

- `zotero-cli edit KLUCZ --help`: `--title`, `--date`, `--publication-title`, `--doi`, `--volume`, `--issue`, `--pages`, `--publisher`, `--isbn`, `--url` i `--field NAZWA=WARTOŚĆ`. Komenda zgłasza pominięte pola niedostępne dla danego typu; sprawdź rezultat, nie tylko kod wyjścia.
- `--creators` przyjmuje tablicę JSON i **zastępuje całą listę autorów/redaktorów**. Zbuduj pełną, zweryfikowaną listę z właściwymi rolami i kolejnością. Używaj bezpiecznego przekazywania argumentów, np. tablicy argumentów subprocess, szczególnie dla JSON i polskich znaków.
- Zmiana typu jest dostępna przez `--field item_type=book` (lub inny właściwy typ). CLI przenosi wspólne pola, ale pola niepasujące do nowego typu mogą zostać usunięte. Przed zmianą zachowaj metadane i sprawdź, co należy przenieść; po zmianie skontroluj typ, pola, twórców oraz załączniki.
- `--tags` i `--collections` w `edit` **zastępują całe listy**. Do zmian przyrostowych używaj `--add-tags` / `--remove-tags` oraz `collections manage`.

## Kolekcje i duplikaty

- `zotero-cli collections manage --item-keys KLUCZ1,KLUCZ2 --add-to KLUCZ_KOLEKCJI` dodaje istniejące rekordy bez usuwania ich z innych kolekcji. Sprawdź wynik i ponownie odczytaj członkostwo.
- `add doi`, `add isbn`, `add url` i importy tworzą lub odnajdują pozycje; najpierw wyszukaj istniejące rekordy. `add doi --help` opisuje `--if-exists`: domyślne `file` może również dodać znalezioną pozycję do kolekcji i dopisać tagi.
- `duplicates find` wyszukuje kandydatów. `duplicates merge --dry-run` pozwala sprawdzić plan; scalenie zmienia bibliotekę, więc wykonuj je wyłącznie w zakresie zadania, po porównaniu metadanych, załączników, notatek i kolekcji. Nie uznawaj samej zbieżności tytułu za dowód identyczności wydań.

## Gdy CLI nie działa

Odczyt lokalny i zapis mogą korzystać z różnych mechanizmów. Sprawdź komunikat i bieżący `--help`: zapis może wymagać dostępnego lokalnego mechanizmu zapisu Zotero albo skonfigurowanego zapisu do biblioteki online. Nie wypisuj danych uwierzytelniających, nie twórz kluczy ani nie zmieniaj konfiguracji bez właściwego upoważnienia. Nie edytuj bezpośrednio bazy SQLite działającego Zotero.

Jeśli CLI nie obsługuje potrzebnej czynności albo zapis nie jest dostępny, ustal przyczynę i rozważ dostępny plugin lub interfejs Zotero. Okno aplikacji i automatyzację GUI traktuj jako rozwiązanie awaryjne; nie zakładaj, że lokalny interfejs tylko do odczytu opisuje wszystkie możliwości `zotero-cli`.
