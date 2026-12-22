# Rekordy i duplikaty

Przed dodaniem wyszukaj istniejące rekordy i porównaj ich tożsamość oraz wydanie. `add --help` opisuje dodawanie z identyfikatora, pliku, BibTeX i CSL JSON. Przy `add doi`, `add isbn`, `add url` i importach sprawdź `--if-exists`: domyślne `file` może dopisać znalezionemu rekordowi kolekcje i tagi.

Przy poprawianiu metadanych korzystaj z odpowiednich wiarygodnych źródeł, np. wydawcy, rejestru DOI lub samej publikacji; liczbę źródeł dopasuj do zadania. `edit KLUCZ --help` opisuje dostępne pola. CLI zgłasza pola pominięte dla danego typu, więc sprawdź rezultat, nie tylko kod wyjścia.

`--creators` przyjmuje JSON i zastępuje całą listę autorów i redaktorów. Podaj pełną zweryfikowaną listę z rolami i kolejnością. Przekazuj argumenty bezpiecznie, np. przez tablicę argumentów subprocess, szczególnie JSON i polskie znaki.

Zmiana typu przez `--field item_type=book` może usunąć pola niepasujące do nowego typu. Przed zmianą zachowaj metadane i ustal, co trzeba przenieść; po niej sprawdź typ, pola, twórców i załączniki.

`duplicates find` pokazuje kandydatów; `duplicates merge --dry-run` pozwala sprawdzić plan. Przed scaleniem porównaj pełne rekordy, wydania, metadane, załączniki, notatki, tagi i kolekcje. Sam tytuł nie dowodzi identyczności. Scalaj wyłącznie w zakresie zadania i sprawdź zachowane powiązania.
