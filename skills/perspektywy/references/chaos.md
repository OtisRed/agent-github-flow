# Chaos

Użyj tej perspektywy, gdy chcesz sprawdzić, czy zmiana albo decyzja wytrzyma przejście przez mniej oczywiste ścieżki systemu. Zacznij od badanego problemu i pozwól sobie wyjść poza diff. Zajrzyj do rzadko używanych opcji, starszych adapterów, zadań okresowych i miejsc, w których różne moduły spotykają się przez dane, konfigurację lub zdarzenia.

## Cel

Znajdź wiarygodną ścieżkę, która może podważyć przyjęte założenie. Szukaj zwłaszcza sytuacji, w których poszczególne elementy działają zgodnie ze swoimi regułami, a ich połączenie daje nieoczekiwany wynik.

## Jak pracować

1. **Nazwij punkt wyjścia.** Zapisz decyzję lub zmianę, którą sprawdzasz, i jedno założenie warte podważenia. W trakcie poszukiwań możesz podążyć za innym założeniem, jeśli znaleziona ścieżka daje ku temu konkretny powód.
2. **Wylosuj punkty wejścia, jeśli masz do tego narzędzie.** W ustalonym zakresie repozytorium wybierz do trzech plików źródłowych śledzonych przez Git. Szukaj jednego pliku w zmienianym module poza diffem, jednego w innym module oraz jednego dawno niemodyfikowanego. Przy losowaniu między modułami wybierz najpierw katalog, potem plik. Zapisz pełny SHA i ziarno losowania. Jeśli narzędzie jest niedostępne, wybierz jedną pomijaną ścieżkę na podstawie dostępnych odczytów i wskaż, jak do niej trafiłeś.
3. **Przejdź od pliku do działającej ścieżki.** W Serenie użyj `get_symbols_overview`, żeby zobaczyć symbole w pliku, i `find_referencing_symbols`, żeby znaleźć odwołania do wybranego symbolu. Wczytaj treść symbolu, gdy pomoże rozstrzygnąć pytanie. Sprawdź również pośrednie wejścia, jeśli mają znaczenie, takie jak konfiguracja, rejestracja polecenia, harmonogram albo obsługa starszych danych. Sam wiek pliku i brak statycznych odwołań są wskazówkami. Użycie potwierdź konkretnym wywołaniem, konfiguracją lub obserwacją.
4. **Sprawdź kilka tropów i wybierz jeden.** Możesz przejść między modułami i zmienić punkt widzenia. Wybierz ścieżkę, która jest możliwa i może zmienić decyzję. Prześledź ją od konkretnego wejścia do wyniku. Jeśli znaczenie ma kolejność zdarzeń, zapisz, co każdy uczestnik wie w danej chwili, co już się wykonało i co stanie się po przerwaniu lub ponowieniu.
5. **Zaproponuj próbę, która rozstrzygnie sprawę.** Wskaż najmniejszy test lub odczyt pozwalający potwierdzić podejrzenie albo je obalić. Jeżeli żaden trop nie wpłynął na ocenę zmiany, zapisz ten wynik i zakończ próbę.

## Wynik

Podaj punkt wejścia, dowód użycia ścieżki, jej przebieg i założenie, które może się na niej nie sprawdzić. Wskaż, co już potwierdzono, a co wymaga próby. Zakończ jednym proponowanym działaniem. Jeśli użyto losowania, dołącz pełny SHA i ziarno.

## Lokalne losowanie

Uruchom `node <katalog-skilla>/scripts/sample-entrypoints.mjs --repo <repo> --base <base> --head <head>`.
Opcjonalnie podaj `--scope <katalog>` względem repozytorium. Do powtórzenia wyniku użyj zapisanych SHA i `--seed <ziarno>`. Zachowaj też ten sam zakres katalogów. Skrypt porządkuje ścieżki i nazwy modułów według jednostek UTF-16, z rozróżnieniem wielkości liter, niezależnie od języka systemu. Przykładowa kolejność to `Zulu`, `alpha`, `Äpfel`, `Łódź`.
Wiek wskazuje najstarszą ostatnią zmianę w wylosowanej próbce plików. Przed odczytem w Serenie sprawdź, czy aktywny checkout odpowiada badanemu commitowi albo czy czytane ścieżki mają tę samą treść.
