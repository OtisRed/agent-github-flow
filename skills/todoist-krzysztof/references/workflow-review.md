# Workflow przeglądu projektu i tygodnia

## Źródło zakresu

Nie przechowuj w skillu na sztywno aktualnych list projektów ani harmonogramów przeglądów. Znajdź właściwe zadanie cykliczne, przeczytaj jego aktualny opis, komentarze i checklistę dzieci. To one określają zakres `Zorganizuj tydzień`, `Zaplanuj pracę` albo przeglądu projektu.

Aktywne dzieci mogą nie pokazywać ukończonych punktów. Jeśli potrzebny jest pełny progres, połącz aktywne podzadania z dostępną historią ukończeń. Gdy historii nie da się odczytać, powiedz, że widzisz tylko aktywne pozycje.

## Widoki wydruku

Wydruk przeglądu zawsze ma dwa wymiary: sposób porządkowania (`strukturalny` albo `chronologiczny`) oraz zakres (`pełny` albo `częściowy`). Jeżeli użytkownik nie wskaże wariantu, dobierz go z prośby:

- sam projekt albo „całość” domyślnie oznacza pełny widok strukturalny;
- wskazana sekcja, nagłówek `*` albo parent oznacza częściowy widok strukturalny;
- prośba o daty, tydzień, terminy lub porządek chronologiczny oznacza widok chronologiczny; wskazana grupa czasu oznacza wariant częściowy, a bez niej — pełny.

Dopytaj tylko, gdy wskazówki są sprzeczne albo nie pozwalają wybrać zakresu bez ryzykownego założenia.

| Widok | Pełny | Częściowy |
|---|---|---|
| Strukturalny | Cały projekt, w kolejności sekcji, z pełnym drzewem parentów, nagłówków `*` i dzieci. | Jedna wskazana sekcja, nagłówek `*` albo parent z pełnym drzewem dzieci. |
| Chronologiczny | Cztery grupy: ten tydzień, kolejny tydzień, późniejsze daty i bez daty. | Jedna wskazana grupa czasu. |

### Zasady wspólne

- Każdy nowy wydruk ustanawia własny zakres referencji: numeracja zaczyna się od `1` i jest ciągła w całym pokazanym zakresie.
- Sekcje, grupy czasu i nagłówki `*` są nienumerowanymi nagłówkami.
- Każdy punkt stosuje kolejność: tytuł, termin, P1–P4, etykiety — zgodnie z formatem terminów z `core-rules.md`. Nie pokazuj technicznych ID.

### Widok strukturalny

- Numeruj kolejne zadania główne ciągle, także po przejściu do następnej sekcji (`1`, `2`, `3`).
- Dzieci zachowują numerację hierarchiczną względem parenta (`1.1`, `1.2`, `1.1.1`).
- W pełnym widoku pokaż opis projektu, wszystkie sekcje i zadania bez sekcji; przed interpretacją przeczytaj opis każdej omawianej sekcji.
- W częściowym widoku ogranicz się do wskazanego fragmentu, ale nie skracaj jego drzewa.

### Widok chronologiczny

- W pełnym widoku użyj dokładnie czterech grup w tej kolejności: ten tydzień, kolejny tydzień, późniejsze daty, bez daty.
- W częściowym widoku pokaż tylko wskazaną grupę czasu.
- Sortuj zadania po terminie, niezależnie od sekcji. Dziecko z własnym terminem pokaż jako samodzielny punkt; parent dopisz tylko wtedy, gdy ułatwia zrozumienie kontekstu.

## Przegląd projektu

1. Pobierz opis projektu, aktualne sekcje i zadania bez sekcji.
2. Wybierz z użytkownikiem właściwy widok wydruku.
3. Pracuj jedną sekcją, a w niej jednym zadaniem naraz, chyba że użytkownik jawnie wybierze batch.
4. Dla zadania podaj aktualny stan, jedną rekomendację i konieczne pytanie.
5. Przed ruchem, merge’em, kasowaniem lub zmianą struktury pokaż plan.
6. Po akceptacji wykonaj zakres, odśwież fragment i ustanów nową numerację dla kolejnego wydruku.
7. Po sekcji podsumuj terminy, punkty i realne wyjątki od lokalnego standardu.

## Audyt względem źródła

Gdy projektem kieruje notatka, mail lub transkrypcja:

1. przeczytaj źródło i świeży snapshot;
2. zmapuj co już istnieje, co wymaga opisu, co jest duplikatem i czego brakuje;
3. rozróżnij fakty potwierdzone od rzeczy `do weryfikacji`;
4. pokaż zmiany fragmentami, nie drukuj bez potrzeby całego projektu;
5. po akceptacji zweryfikuj każdy zmieniony obiekt.

## Domknięcie

Po przejrzeniu wszystkich sekcji pobierz finalny snapshot projektu. Wskaż tylko świadome wyjątki i otwarte ogonki. Punkt projektu w zadaniu przeglądowym odhacz dopiero po wyraźnej akceptacji albo jednoznacznym poleceniu. Następnie odśwież checklistę i pokaż kolejny nieukończony punkt, ale nie zaczynaj go omawiać bez prośby.

Marker `✅` oznacza omówienie zadania, nie jego wykonanie. Może współistnieć z `zaplanuj`, `czeka` i `epic`.
