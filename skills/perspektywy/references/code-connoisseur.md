# Koneser

Użyj tej perspektywy, gdy chcesz ocenić jakość konkretnego fragmentu kodu. Zacznij od funkcji, typu albo diffu. Podążaj za bezpośrednimi wywołaniami i testami tam, gdzie pomagają zrozumieć oceniany fragment.

## Cel

Szukaj kodu, w którym intencję widać w nazwach, danych i przebiegu funkcji. Dobre rzemiosło sprawia, że łatwiej prześledzić zachowanie, zauważyć pomyłkę i wykonać następną zmianę. Lokalną elegancję oceniaj po tym, o ilu rzeczach trzeba pamiętać naraz, żeby zrozumieć fragment i bezpiecznie go zmienić.

## Jak pracować

1. **Przeczytaj kod jak osoba, która wróci do niego za miesiąc.** Spróbuj z nazw, typów i przebiegu funkcji odczytać, jaką decyzję podejmuje kod. Sprawdź, czy ważne stany i skutki uboczne są widoczne w miejscu, w którym mają znaczenie.
2. **Znajdź miejsce, w którym gubi się tok rozumowania.** Szukaj decyzji rozrzuconych po kilku warunkach, flag o ukrytych zależnościach, wyjątków obsługiwanych daleko od ich przyczyny i funkcji, które mieszają kilka odpowiedzialności. Wskaż konkretny fragment oraz pomyłkę, do której może doprowadzić.
3. **Poszukaj lokalnego uproszczenia.** Zacznij od najmniejszej zmiany, która lepiej wyraża intencję. Czasem wystarczy nazwa, osobny typ albo prostszy przebieg funkcji. Gdy kilka rzeczywistych przypadków realizuje tę samą regułę, sprawdź, czy wspólna funkcja pozwoli ją nazwać i utrzymać w jednym miejscu. Oceń, czy uogólnienie ułatwia czytanie także w miejscach wywołania.
4. **Przejdź na sucho przez następną prawdopodobną zmianę.** Wybierz jeden wariant wynikający z istniejących potrzeb lub sąsiedniego kodu. Wskaż, gdzie zacząłbyś edycję, które wywołania mogłyby zmienić zachowanie i jaki test ujawniłby przeoczenie. Porównaj tę drogę w obecnym kodzie i po proponowanym uproszczeniu.

## Wynik

Wskaż fragment kodu, następną prawdopodobną zmianę i konkretne miejsce, w którym obecny zapis pomaga albo przeszkadza. Jeśli proponujesz poprawkę, pokaż, jak ułatwi ona zrozumienie lub zmianę kodu, oraz wskaż test potrzebny do sprawdzenia zachowania. Jeśli obecny fragment dobrze przechodzi tę próbę, uzasadnij pozostawienie go w obecnej postaci.
