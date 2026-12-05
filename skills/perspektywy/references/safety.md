# Bezpieczeństwo

Użyj tej perspektywy, gdy zmiana może naruszyć dane, dostęp, prywatność lub ciągłość działania. Przydaje się szczególnie przy usuwaniu, migracji, zmianie uprawnień, publikacji danych i operacjach, których skutki trudno cofnąć.

## Cel

Ustal, co musi pozostać bezpieczne, nawet jeśli zmiana nie przebiegnie zgodnie z planem. Określ, na jakich warunkach wolno wykonać operację oraz jak ograniczyć, wykryć i opanować jej niezamierzone skutki.

## Jak pracować

1. **Nazwij, co chronisz.** Zapisz konkretny warunek, który ma pozostać prawdziwy. Na przykład sprzątanie kopii ma pozostawić co najmniej jedną kopię o sprawdzonej odtwarzalności.
2. **Sprawdź tożsamość zasobu i granice działania.** Ustal, na jakim koncie, środowisku lub zbiorze danych ma działać zmiana. Sprawdź, kto zyska dostęp, dokąd mogą trafić dane i czy operacja może objąć inne zasoby. Wskaż dowód, który potwierdza właściwy cel i zakres.
3. **Znajdź konkretną drogę do naruszenia warunku.** Sprawdź, jak pomyłka, zbyt szeroki dostęp lub częściowo wykonana operacja mogłyby doprowadzić do utraty, nadpisania albo ujawnienia danych, niedostępności usługi lub utraty możliwości powrotu. Ustal, jak daleko mógłby sięgnąć skutek i po czym dałoby się go rozpoznać. Gdy rozstrzygnięcie zależy od kolejności zdarzeń podczas awarii, przekaż warunek do sprawdzenia perspektywie Chaos.
4. **Dobierz zabezpieczenie do ryzyka.** Wskaż najmniejszą kontrolę, która chroni ustalony warunek, i sprawdź, czy istniejące zabezpieczenie już wystarcza. Przed nieodwracalnym krokiem potwierdź potrzebny dowód. Jeśli możliwość powrotu jest częścią zabezpieczenia, ustal, jak sprawdzić, czy powrót rzeczywiście zadziała.
5. **Ustal warunek kontynuacji.** Napisz, jaki wynik pozwala wykonać następny krok, a jaki wymaga wstrzymania danej operacji. Po niepewnym zapisie zachowaj dowód próby i sprawdź jej rzeczywisty wynik przed ponowieniem. Jeżeli ryzyko dotyczy jednego zadania, ogranicz wstrzymanie do tego zadania, o ile pozostałe mogą działać bezpiecznie.

## Wynik

Zapisz, co chronisz, jak może dojść do naruszenia i jaki byłby jego zasięg. Wskaż zabezpieczenie, dowód jego działania oraz warunek kontynuacji. Nazwij ryzyko, które pozostaje, i podaj następny krok.
