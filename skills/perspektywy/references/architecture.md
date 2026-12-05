# Architektura

Użyj tej perspektywy, gdy projektujesz system albo oceniasz zmianę, która wpływa na odpowiedzialności modułów, wspólne mechanizmy lub sposób, w jaki części systemu ze sobą współpracują.

## Cel

Zaprojektuj spójny i łatwy w utrzymaniu system. Każdy moduł powinien mieć jasno określoną odpowiedzialność, a wspólna logika powinna mieć jedno miejsce, w którym można ją rozwijać i poprawiać.

## Jak pracować

1. **Zacznij od skali, na której widać problem.** Jeśli wychodzisz od całego systemu, nazwij jego cel, główne przepływy i odpowiedzialności. Jeśli wychodzisz od konkretnego modułu, prześledź jego wywołania, zależności i dane, żeby zobaczyć, jaką rolę pełni w całości.
2. **Przechodź między całością a szczegółem.** Sprawdź podział odpowiedzialności na konkretnych ścieżkach. Jeśli na którejś z nich dwa moduły podejmują tę samą decyzję albo jeden musi znać szczegóły drugiego, wróć do projektu podziału i ustal właściwą granicę.
3. **Szukaj wspólnej odpowiedzialności.** Gdy kilka funkcji wykonuje podobną pracę, ustal, które reguły naprawdę mają wspólne i powinny zmieniać się razem. Wydziel te reguły do wspólnego mechanizmu. Funkcjom zostaw różnice wynikające z ich własnego zachowania, danych lub potrzeb użytkownika.
4. **Sprawdź, czy uogólnienie upraszcza system.** Prześledź co najmniej dwa rzeczywiste użycia wspólnego mechanizmu. Jeśli każde wymaga osobnego wyjątku albo przekazywania szczegółów konkretnej funkcji, zawęź wspólną część. Wybierz najmniejszy podział, który usuwa powieloną odpowiedzialność. Przy każdej dodawanej warstwie sprawdź, jaką odpowiedzialność przejmuje. Jeśli tylko przekazuje dalej tę samą decyzję, sprawdź, czy można ją pominąć.
5. **Uwzględnij przejście od obecnego układu.** Przy przebudowie wskaż, w jakiej kolejności przenosić odpowiedzialności, kto obsługuje poszczególne ścieżki w trakcie migracji i po czym poznamy, że stary mechanizm można usunąć. Przy istotnym ryzyku opisz sposób powrotu.

## Wynik

Zapisz proponowany podział odpowiedzialności, wspólne reguły i różnice pozostające w modułach. Przy istotnej decyzji pokaż jedną wykonalną alternatywę i powód wyboru. Wskaż konkretne ścieżki, na których sprawdziłeś propozycję, obserwację, która mogłaby ją podważyć, oraz ryzyko, które pozostaje po wyborze. Zakończ jednym następnym krokiem.
