# WordPress UEP: pola, języki i kontrola

Mapa wynika z obsługi panelu 13 października 2026 r. Potwierdzaj bieżące etykiety i układ. Nie zapisuj w skillu tokenów, haseł ani nonce.

## Pola do sprawdzenia — niezależnie w PL i EN

| Obszar | Oczekiwany rezultat |
|---|---|
| Tytuł WordPress | Tytuł nowego wydarzenia, poprawny język i slug |
| Text Photo | Właściwy nagłówek, tekst i ilustracja; zgodny typ i układ |
| Zajawka | Aktualne, samodzielne streszczenie; bez tekstu poprzednika |
| SEO | Aktualne `og:title`, `og:description` i `og:image` |
| Osobne pola meta | Jeśli włączone „Inne treści dla wyszukiwarek?”, także aktualne title/description meta |
| Obrazek wyróżniający | Wybrane zdjęcie przewodnie i sensowny kadr miniatury |
| Photo Gallery | Wszystkie źródłowe fotografie, nagłówek w danym języku, zgodna kolejność |
| Sekcje | Instytut oraz właściwa katedra, jeśli wynika z materiału |
| Języki | Właściwy język i istniejący odpowiednik powiązany w obie strony |
| Publikacja | Żądany status, widoczność i data; potwierdzony końcowy zapis |

Fotografia przewodnia występuje w trzech niezależnych ustawieniach: obrazek wyróżniający, Text Photo i SEO. Galeria jest czwartym obszarem fotografii. Poprawka zdjęcia powinna objąć wszystkie właściwe miejsca w obu językach. Różne rozmiary i rozszerzenia wygenerowane dla tego samego załącznika nie oznaczają różnych fotografii.

Po duplikowaniu sprawdź również nieaktywne cytaty, linki, przyciski, pliki, puste/dodatkowe sekcje, nagłówki i stopki. Nie przepisuj pól spoza zakresu zlecenia, jeśli zawierają potrzebną treść. Czyść pozostałości wzorca przed publikacją szkicu.

## Sekcje

Mapę sekcji, nazwy i przykłady odczytaj z lokalnego pliku `C:\Offline\Umiejętności\Aktualności Instytutu UEP\wordpress-uep.md`, jeśli jest dostępny. Potwierdź sekcje właściwe dla obu języków w bieżącym panelu.

Nie przypisuj katedry wyłącznie na podstawie autora wiadomości. Zablokowane sekcje pozostaw zgodnie z uprawnieniami konta.

## Polylang

Panel Języki pozwala dodać wersję drugiego języka. Jeżeli wersja już istnieje, wyszukaj jej tytuł w polu Tłumaczenie, wybierz konkretną sugestię i zapisz wpis. Samo wpisanie tekstu w autocomplete nie tworzy powiązania. Potwierdź ID wybranego odpowiednika, odnośnik „Edytuj tłumaczenie…” i powiązanie zwrotne.

Nie zakładaj, że opcje „Włącz duplikację treści” lub „Synchronizuj ten wpis” bezpiecznie synchronizują zredagowane teksty. Sprawdź ich zakres przed użyciem. Treści PL i EN, sekcje i fotografie kontroluj osobno.

## Specyfika panelu ACF i zapisu

- Pomijaj `.acf-clone`: to ukryte szablony układów, a nie aktywne sekcje wpisu.
- Odczytuj aktualne pola i etykiety. Indeksy dostępności i ID edytora TinyMCE zmieniają się między zapisami. Przy TinyMCE używaj widocznego edytora lub jego trybu tekstowego; zachowaj akapity i linki.
- Ikony przy zdjęciu pojawiają się po najechaniu/aktywacji jego obszaru. „Edytuj” może otwierać metadane załącznika, a nie wybór innego zdjęcia. Dla podmiany użyj usunięcia powiązania z pola i „Dodaj obrazek”, następnie wybierz istniejący załącznik. Nie usuwaj pliku z biblioteki mediów.
- Wyszukiwanie mediów oraz sortowanie galerii działają asynchronicznie. Poczekaj na wynik i sprawdź nazwę/URL wybranej fotografii lub nową kolejność, zanim zapiszesz wpis.
- Przełączniki ACF mogą wymagać kliknięcia widocznego „Tak/Nie”, zamiast natywnego checkboxa. Odczytaj końcowy stan.
- Rozróżniaj zapis metadanych zdjęcia, „Aktualizuj” wewnątrz galerii i główny zapis wpisu. Po poprawkach potwierdź dane po ponownym odczycie i na podglądzie.
- Nieaktywne pola warunkowe mogą nie zapisywać pustej wartości. Czyść je w szkicu z aktywnym odpowiednim typem, zapisz, przywróć docelowy typ i ponownie zapisz. W opublikowanym wpisie nie przełączaj tymczasowo publicznego układu tylko w celu sprzątania nieaktywnego pola; odnotuj pozostałość lub opracuj korektę bez zmiany widocznej treści.
- Komunikat z poprzedniego zapisu nie jest dowodem nowego. Sprawdź zakończenie bieżącej nawigacji i świeży stan pól.

## Kontrola na podglądzie / publicznej stronie

Porównaj treść, kolejność akapitów, fotografie, kadr i pełną galerię. Potwierdź załadowanie wszystkich obrazów. Dla publicznych wpisów sprawdź permalink, język strony, przełącznik PL–EN oraz rzeczywiste `og:title`, `og:description`, `og:image`, canonical i `hreflang`. Zmiana metadanych strony nie potwierdza odświeżenia pamięci podręcznej podglądów w serwisach społecznościowych.

Po częściowym powodzeniu publikacji raportuj osobno status PL i EN. Wznów od nieukończonego kroku.
