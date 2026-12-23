---
name: zotero-cli
description: "Pracuj z lokalną biblioteką Zotero przez zotero-cli: wyszukuj i weryfikuj pozycje, poprawiaj metadane, zarządzaj kolekcjami oraz sprawdzaj załączniki i duplikaty. Używaj, gdy zadanie dotyczy biblioteki Zotero lub jej rekordów."
---

# Zotero przez CLI

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

Preferuj `zotero-cli` także przy zmianach; GUI jest rozwiązaniem awaryjnym. Sprawdź `zotero-cli --help` i pomoc wybranej komendy: możliwości i opcje zależą od zainstalowanej wersji.

Przed pracą sprawdź, czy Zotero jest uruchomione (Windows: `Get-Process -Name zotero -ErrorAction SilentlyContinue`). Jeśli jest zamknięte, uruchom je, gdy jest potrzebne do lokalnej usługi lub zapisu, i sprawdź gotowość usługi; sam proces jej nie dowodzi. Niektóre odczyty lokalne działają bez uruchomionej aplikacji. Ustal właściwą bibliotekę przez `zotero-cli --json get libraries`; nazwy i klucze kolekcji potwierdzaj w aktualnym stanie.

Odczytaj odpowiednią instrukcję tylko wtedy, gdy jest potrzebna:

- [Wyszukiwanie](references/wyszukiwanie.md) — wyszukiwanie, dopasowanie DOI i odczyt danych.
- [Rekordy i duplikaty](references/rekordy-i-duplikaty.md) — import, edycja, zmiana typu, porównanie i scalanie.
- [Kolekcje i tagi](references/kolekcje-i-tagi.md) — członkostwo, tagi i kolejki.
- [Pliki i adnotacje](references/pliki-i-adnotacje.md) — załączniki, PDF, notatki i adnotacje.

Przy organizowaniu osobistej biblioteki użytkownika najpierw odczytaj jej aktualną notatkę „Zasady organizacji biblioteki”. Jeśli istnieje prywatny plik `C:/Offline/Organizacja/Zotero/profil-biblioteki.json`, użyj jego pól `library_type`, `library_id`, `note_key` i `note_title`; odczytaj notatkę przez `zotero-cli --json get metadata KLUCZ`, potwierdź bibliotekę, typ i tytuł oraz przeczytaj pole `note`. W Windows sprawdź kodowanie wyniku zgodnie z [instrukcją wyszukiwania](references/wyszukiwanie.md). Lokalny identyfikator biblioteki w `get libraries` i identyfikator użytkownika w odpowiedzi API mogą się różnić; nie utożsamiaj ich bez sprawdzenia. Jeśli pliku nie ma, spróbuj wyszukać notatkę po dokładnym tytule w ustalonej bibliotece. Pusty wynik wyszukiwania ani ograniczonej listy notatek nie dowodzi jej braku. Gdy nie da się wiarygodnie ustalić klucza, poproś użytkownika o identyfikację notatki i zapisz jej potwierdzony klucz w prywatnym pliku. Przy braku dostępu lub niejednoznacznym wyniku zgłoś blokadę zamiast odtwarzać zasady z pamięci. Przy ogólnych pytaniach o CLI ani samym wyszukiwaniu publikacji nie musisz czytać profilu.

Zapisuj tylko zmiany objęte zadaniem. Przed zapisem odczytaj bieżący stan i sprawdź tożsamość pozycji; po zapisie odczytaj wynik i istotne niezmienione powiązania. Nie nadpisuj cennych pól niepewnymi danymi ani równoległych zmian użytkownika. Przy edycji autorzy, tagi i kolekcje mogą być zastępowane w całości; dokładne zasady są w odpowiednich referencjach. Nie edytuj bezpośrednio bazy SQLite działającego Zotero.

Odczyt i zapis mogą korzystać z różnych mechanizmów. Jeśli CLI nie działa, sprawdź błąd, gotowość lokalnej usługi i pomoc wybranej komendy. Zapis może wymagać lokalnego mechanizmu Zotero albo skonfigurowanego zapisu online. Nie wypisuj kluczy ani pełnej konfiguracji zawierającej dane dostępowe; nie twórz kluczy i nie zmieniaj konfiguracji bez upoważnienia. Rozróżniaj wtyczkę samego Zotero od pluginu Codexa.
