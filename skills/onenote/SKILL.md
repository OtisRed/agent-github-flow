---
name: onenote
description: Pracuj z notesami OneNote, odnajduj i porządkuj strony, twórz notatki ze źródeł i umieszczaj dokumenty jako załączniki lub wydruki. Użyj, gdy użytkownik chce czytać albo zmieniać zawartość lub strukturę OneNote.
---

# OneNote

Najpierw ustal właściwy notes, sekcję, stronę i zakres żądania. Sprawdź bieżący stan, w tym kolejność i poziomy stron. Istniejące treści, załączniki i relacje zachowuj; nie traktuj pustego tytułu ani strony z wydrukiem jako zbędnych bez sprawdzenia zawartości.

## Wybór sposobu pracy

- Jeżeli dostępne jest rozszerzenie Reflex/VSone, najpierw sprawdź jego aktualny kontekst i oferowane operacje MCP. To lokalny mirror: indeks, pobraną treść, oczekującą zmianę oraz zmianę zapisaną w OneNote traktuj jako osobne stany. Odczyt lub wynik `queued` nie jest potwierdzeniem publikacji.
- Przy pracy w już otwartym notesie lub gdy potrzebnej operacji nie udostępnia konektor, użyj interfejsu OneNote przez dostępne narzędzie obsługi komputera. Kieruj się faktycznie widocznym stanem; jeśli operacja lub przeciąganie zawiedzie, sprawdź wynik przed ponowieniem. Nie zakładaj, że zmiana widoczna przed synchronizacją jest trwała.
- Przed użyciem specyficznych operacji VSone sprawdź ich aktualne opisy narzędzi i instrukcje rozszerzenia. Nie zastępuj ich historycznymi komendami ani bezpośrednimi zmianami plików mirrora.

## Strony i hierarchia

Przy porządkowaniu najpierw sprawdź kolejność stron i ustal docelowy układ. W OneNote relacja podstrony zależy od kolejności oraz wcięcia: **najpierw przenieś stronę w odpowiednie miejsce, potem ustaw poziom**. Przeciąganie może przesunąć stronę lub grupę inaczej niż oczekiwano; zweryfikuj zarówno rodzica, jak i ewentualne podstrony. Po zmianie sprawdź widok rozwinięty i, gdy to pomaga, zwinięty; nie opieraj potwierdzenia tylko na samym komunikacie o przesunięciu.

W VSone `set_page_level` przy poziomie dodatnim wymaga właściwego poprzedzającego rodzica w tej samej sekcji; samo ustawienie poziomu nie jest dowodem zmiany kolejności. Jeżeli narzędzie nie umie wykonać potrzebnego przeniesienia, nie obchodź ograniczenia edycją mirrora ani nie twórz duplikatu bez potrzeby.

## Materiały źródłowe

Rozpoznaj rodzaj i zawartość każdego materiału: wiadomość e-mail może być sama materiałem do notatki, a nie zbiorem dalszych załączników. Odczytaj rzeczywiste pliki, w tym obrazy wizualnie, zanim je streścisz. Gdy użytkownik chce notatkę, zapisz użyteczne informacje, źródło i datę; odróżnij cytat od własnego opracowania. Gdy chce oryginał lub wydruk, zachowaj wskazany plik lub jego uzgodniony wydruk, a streszczenie dodaj tylko jako uzupełnienie. Jeśli nie można wstawić pliku, powiedz to wprost; tekstowa notatka nie dowodzi, że załącznik jest na stronie.

## Zapis i sprawdzenie

W kolejce VSone sprawdź zakres oraz status przed publikacją. `request_safe_push` obejmuje całą bieżącą kolejkę i wymaga wyraźnego polecenia użytkownika dla tej całej kolejki; nie rozszerzaj zgody na pojedynczą stronę. Po zapisie odczytaj stronę i strukturę w miejscu docelowym, sprawdź obecność wymaganych wydruków i załączników oraz stan synchronizacji. Przy błędzie lub nieznanym wyniku wyjaśnij, co rzeczywiście zapisano i co pozostaje do zrobienia.
