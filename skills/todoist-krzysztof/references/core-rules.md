# Reguły rdzeniowe

## Pierwszeństwo źródeł

Rozstrzygaj sprzeczności w kolejności:

1. twarde ograniczenia narzędzi, API i bezpieczeństwa;
2. jednoznaczna decyzja użytkownika w bieżącej rozmowie;
3. najbardziej lokalny aktualny opis w Todoist: zadanie, parent lub nagłówek `*`, sekcja, projekt;
4. globalna domyślna reguła skilla;
5. starsze komentarze, historyczne notatki i pamięć.

Komentarz jest źródłem lub historią. Granicę między opisem a komentarzem stosuj zgodnie z `task-system.md`; nie promuj do opisu informacji wyłącznie dlatego, że jest przydatna przy pojedynczym wykonaniu.

## Głębokość odczytu

### Konkretne zadanie lub batch do pięciu

Przeczytaj:

1. aktualne dane zadania;
2. opis projektu i sekcji;
3. opisy nadrzędnych parentów oraz nagłówków `*`;
4. pełny opis zadania;
5. wszystkie strony komentarzy;
6. wszystkie załączniki.

Zawsze sprawdź, czy istnieją załączniki. Obraz otwórz i oceń wizualnie. PDF lub dokument odczytaj właściwym narzędziem. Jeżeli formatu nie da się sprawdzić, powiedz dokładnie którego pliku nie odczytano. Nie wnioskuj o braku kodu, zdjęcia, linku lub numeru wyłącznie z pustego opisu. W Codexie użyj najpierw dostępnego `view_attachment` z URL-em z `fileAttachment.fileUrl`; obejrzyj zwrócony obraz. Gdy dostępne narzędzie nie pozwala odczytać pliku, nazwij lukę zamiast deklarować pełny odczyt.

### Większa lista

Na prośbę wyłącznie o listę pobierz lekki indeks metadanych. Jeśli potrzebna jest analiza, pracuj kolejnymi paczkami po maksymalnie pięć i dla każdej zastosuj pełny odczyt. Nie udawaj pełnego audytu elementów, których komentarzy i plików nie sprawdzono.

Pełny odczyt nie oznacza rozwlekłego wydruku. Agent ma znać kontekst, użytkownik ma zobaczyć tylko informacje potrzebne do decyzji.

## Narzędzia w Codexie

Nazwy z łącznikami w tym skillu oznaczają operacje, nie dosłowne identyfikatory narzędzi. W bieżącej liście narzędzi wyszukaj odpowiednik z podkreśleniami, np. `reschedule_tasks` lub `update_tasks`, i sprawdź jego aktualny schemat. Preferuj konektor wtyczki Todoist; serwer `mcp__todoist__...` jest fallbackiem zgodnie z `SKILL.md`.

- Przy odczycie komentarzy używaj `limit: 10` i paginuj przez `nextCursor` aż do końca; nie traktuj pierwszej strony jako pełnej historii.
- Domyślny zakres własnych zadań to `unassignedOrMe`; filtr wyłącznie przypisanych pomija prywatne nieprzypisane zadania.
- Daty względne i dzień tygodnia sprawdzaj w strefie `Europe/Warsaw` na bieżącą datę sesji.
- `labels` w `update_tasks` zastępuje całą listę: pobierz aktualne etykiety i zachowaj wszystkie poza tymi, których zmianę zlecono. Marker `✅` respektuje wyjątki lokalne i tryb samego wydruku.
- Priorytet wysyłaj jako `p1`–`p4`, nie jako liczbę; batch `update_tasks` ma maksymalnie 25 elementów. Dla pozostałych operacji sprawdź limity w schemacie.
- Przy dodawaniu wewnętrznego komentarza, którego zapis został zlecony, użyj `notifyUsers: ["none"]`, jeśli schemat wspiera ten parametr, chyba że użytkownik jawnie chce powiadomić współpracowników.

## Bezpieczne operacje

### Daty i cykliczność

- Przed zmianą daty sprawdź pole `recurring`.
- Przesunięcie bieżącej instancji wykonaj przez `reschedule-tasks`.
- Pierwszą datę zadania bez terminu i bez cyklu można ustawić przez `update-tasks` z `dueString`.
- Zmieniaj wzorzec cykliczności przez `update-tasks` wyłącznie po jawnym poleceniu zmiany wzorca.
- Aby definitywnie zakończyć rutynę: najpierw `update-tasks` z `dueString: "remove"`, potem `complete-tasks`, następnie sprawdź brak nowej instancji.
- Termin umówionej wizyty lub spotkania zmieniaj tylko po pytaniu albo jednoznacznym poleceniu.

### Przenoszenie i przypisywanie

- Przenieś zadanie przez `update-tasks`, przekazując wyłącznie nowy cel strukturalny.
- Nie odsyłaj istniejących `projectId`, `sectionId` ani `parentId`, jeśli nie wykonujesz ruchu.
- Przy ruchu użyj tylko potrzebnego celu. Nie próbuj odczepiać przez `parentId: null`.
- Zadanie z prywatnego Inboxa najpierw przenieś do projektu współdzielonego, zweryfikuj ruch, a dopiero potem przypisz przez `manage-assignments`.
- Przed przypisaniem potwierdź, że wskazana osoba współpracuje w projekcie docelowym.

### Kończenie i kasowanie

- `complete-tasks` stosuj tylko do realnie wykonanej pracy; odhaczenie uruchamia automatyzacje.
- Screenshot, sam link, forward, duplikat i techniczny nośnik informacji usuń przez `delete-object` po zachowaniu istotnej treści.
- Nie usuwaj domniemanego duplikatu, dopóki nie potwierdzisz pełnego pokrycia kontekstu.
- Przy obiektach powiązanych z Goal najpierw odłącz wymagane powiązanie, dopiero potem kasuj.

### Batch i weryfikacja

- Preferuj narzędzia batchowe, gdy elementy mają ten sam typ operacji.
- Zmianę daty i zmianę metadanych wykonuj właściwymi oddzielnymi mechanizmami.
- Po częściowym błędzie nie powtarzaj udanych elementów.
- Po każdej większej zmianie pobierz świeży snapshot zmienionego fragmentu.
- Nie uznawaj `queued` lub samego sukcesu wywołania za dowód, jeśli wynik można odczytać i zweryfikować.

## Granica akceptacji

Routing, kasowanie, merge, struktura parent/child, przypisanie, wzorzec cykliczności oraz masowa zmiana opisów wymagają wcześniejszej propozycji, chyba że użytkownik wydał już jednoznaczne polecenie obejmujące dokładnie ten zakres. „Zgadzam się” zatwierdza pełną, ostatnią jednoznaczną propozycję; nie zatwierdza ukrytych rozszerzeń.

## Format odpowiedzi

- Nie pokazuj widżetów ani surowych obiektów Todoist.
- Nie drukuj domyślnie ID, współrzędnych, identyfikatorów użytkowników, dat utworzenia ani danych technicznych pliku.
- Przy zadaniu pokazuj: numer referencyjny, tytuł, następnie termin, na końcu priorytet P1–P4 i etykiety. Dodaj jednozdaniowy kontekst tylko gdy pomaga w decyzji.
- Termin formatuj jako `dziś, [dzień tygodnia], [pełna data]` dla dzisiejszej daty; `jutro, [dzień tygodnia], [pełna data]` dla następnej; od pojutrza `[dzień tygodnia], [pełna data]`. Brak terminu nazwij wprost: `bez daty`. Przy deadline dopisz jego znaczenie: `deadline: [data]` dla granicy zewnętrznej albo `powrót na agendę: [data]` dla zadania `później` bez takiej granicy.
- Strukturę numeruj `1`, `1.1`, `1.1.1`.
- Numery użytkownika odnoszą się do ostatniego wydruku aż do pokazania nowej numeracji.
- Po zmianie struktury lub większym batchu odśwież listę i numerację.
- Istotny komentarz lub załącznik streść; nie kopiuj niepotrzebnie kodów dostępu ani danych wrażliwych.

## Tryby rozmowy

- „Tylko wydrukuj” — stan bez sugestii i zmian.
- „Jedziemy po kolei” — jedno zadanie, jedna główna rekomendacja, konieczne pytanie i stop.
- „Przejrzyj sekcję” — najpierw lista, potem kolejne zadania pojedynczo.
- „Uporządkuj sam” — najpierw pokaż zakres batcha; wykonaj dopiero po akceptacji.
- „Holistycznie” — szukaj zależności, przeciążenia, brakujących kroków i tematów do OneNote.
