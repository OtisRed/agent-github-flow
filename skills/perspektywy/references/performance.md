# Wydajność

Użyj tej perspektywy, gdy czas odpowiedzi, przepustowość, zużycie zasobów lub limit zewnętrznej usługi wpływa na działanie systemu pod konkretnym obciążeniem.

## Cel

Ustal, która część przepływu ogranicza wynik odczuwany przez użytkownika lub kolejny etap procesu. Zaproponuj zmianę, której efekt można zmierzyć przy zachowaniu wymaganej poprawności.

## Jak pracować

1. **Nazwij wynik, który ma znaczenie.** Wybierz główną metrykę i określ, gdzie pomiar się zaczyna i kończy. W kolejce AGF może to być czas od zamknięcia issue do pojawienia się `done`. Jeśli mamy uzgodniony cel, zapisz go przed pomiarem.
2. **Ustal obciążenie i punkt odniesienia.** Wybierz przypadek bliski temu, w którym pojawia się problem. Zanotuj wersję, środowisko i to, co wpływa na porównanie, np. wielkość kolejki, liczbę równoległych operacji albo stan pamięci podręcznej. Zmierz obecne zachowanie lub wykorzystaj wiarygodny pomiar z tego samego scenariusza.
3. **Znajdź wąskie gardło.** Rozdziel czas wykonywania pracy od czasu oczekiwania na kolejkę, sieć, blokadę, ponowienie lub odnowienie limitu. Sprawdź najpierw etap, którego skrócenie może zmienić wynik całego przepływu. Jeśli opóźnienie dotyka głównie najwolniejszych operacji, sprawdź ich czasy osobno.
4. **Sprawdź jedną zmianę.** Porównaj wynik przed i po przy tym samym obciążeniu. Sprawdź, czy poprawa zachowuje wymagane zachowanie i czy nie przenosi kosztu na inny etap, np. zwiększając użycie pamięci albo liczbę wywołań API. Gdy brakuje pomiaru, wskaż najkrótszą próbę, która pozwoli podjąć decyzję.

## Wynik

Podaj metrykę, obciążenie, wynik bazowy i zaobserwowane wąskie gardło. Jeśli zmiana została zmierzona, podaj wynik po zmianie oraz zauważony koszt uboczny. Jeśli dowody pozwalają jedynie postawić hipotezę, nazwij brakujący pomiar. Zakończ jednym działaniem, które wynika z tego, co wiemy.
