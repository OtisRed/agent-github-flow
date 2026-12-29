# Praca w interfejsie Canvy

Interfejs i dostępność narzędzi mogą się zmieniać. Korzystaj z aktualnej dokumentacji, drzewa dostępności i widoku; nie traktuj dawnych indeksów ani współrzędnych ekranu jako trwałych. Preferuj kontrolki nazwane, a przy pracy z geometrią obejrzyj wynik wizualnie. Nie sięgaj do wewnętrznych API ani skryptów strony jako zamiennika zwykłej obsługi, o ile użytkownik nie zażądał innej metody.

## Tekst i grupy

- Pojedyncze kliknięcie często wybiera grupę, a kolejne może wybrać jej zawartość lub uruchomić edytor. Zweryfikuj zaznaczenie przed pisaniem, usuwaniem lub przesuwaniem.
- Przy zamianie tylko jednej linii nie zaznaczaj przypadkiem granicy akapitu: wklejenie może połączyć wiersze lub przejąć niewłaściwy styl. Sprawdź podział wierszy, kursywę, pogrubienie i odsyłacze. Jeśli wynik odbiega, cofnij i zweryfikuj przywrócony stan.
- Panel warstw pomaga zaznaczyć elementy położone pod innymi lub należące do jednego bloku. Przed ruchem sprawdź obwiednię i listę zaznaczonych obiektów: zaznaczenie obszarem może objąć tło albo sąsiednią kolumnę.
- Przed czasowym grupowaniem sprawdź zagnieżdżenie. Rozgrupowanie może rozbić również pierwotną grupę; po operacji porównaj strukturę z wcześniejszą. Jeśli nie da się jej bezpiecznie zachować, wybierz inny sposób przesunięcia.
- Cofanie i ponawianie może obejmować inną operację niż oczekiwano. Sprawdź wynik po każdym użyciu i uwzględnij ewentualne zmiany użytkownika.

## Geometria

- W panelu Położenie odczytaj dla istotnych elementów X, Y, szerokość i wysokość. Oblicz odstęp między dołem wcześniejszego elementu a górą kolejnego; nie zakładaj, że obwiednia tekstu dokładnie odpowiada widocznym literom.
- Zdefiniuj, czy wyrównujesz odstępy między sekcjami, między belką a opisem, czy też marginesy strony. Dla rozmieszczenia N elementów na danym odcinku odejmij sumę ich wysokości i podziel pozostałą przestrzeń przez liczbę uwzględnionych przerw. Nie uwzględniaj skrajnych marginesów, jeśli nie należą do uzgodnionego zakresu.
- Gdy pozycjonujesz pola względem logotypu, porównuj widoczne krawędzie i środki, a także ramki oraz wewnętrzne przezroczyste marginesy. Te same współrzędne X mogą dać różne odstępy wizualne. Datę pod logo oceniaj względem jego środka, a nie tylko kontenera.
- Po zmianie powtórz odczyt każdego wymaganego odstępu lub środka, także po ewentualnym zawinięciu tekstu. Podaj tolerancję, gdy edytor zaokrągla pomiary; nie twierdź o identycznych odstępach na podstawie samego podglądu.

## Elementy i zapis

- Przed zastąpieniem zasobu sprawdź w szczegółach, czy wybrany element spełnia warunki użytkownika, np. jest bezpłatny. Po zamianie obejrzyj przycięcie, czytelność i całą stronę.
- Po zmianie linku sprawdź w interfejsie jego adres oraz zakres podlinkowanego tekstu, zachowując istniejące odsyłacze poza zakresem.
- Zapis sprawdź w interfejsie Canvy. Ocena gotowości obejmuje wszystkie zmienione strony; jeśli tekst nachodzi lub wychodzi poza stronę, ujawnij to użytkownikowi i nie określaj układu jako gotowego.
