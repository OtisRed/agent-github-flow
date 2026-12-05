# UX

Użyj tej perspektywy, gdy projektujesz albo oceniasz ścieżkę użytkownika w interfejsie, narzędziu CLI, powiadomieniu lub automatyzacji. Zacznij od sytuacji, w której ktoś próbuje wykonać pracę, i sprawdź, czy rozwiązanie pomaga mu osiągnąć cel oraz rozpoznać wynik.

## Cel

Zrozum, co użytkownik chce osiągnąć i w jakich warunkach działa. Zaprojektuj ścieżkę, która pomaga mu wykonać zadanie, zorientować się w stanie systemu i odzyskać kontrolę, gdy coś pójdzie źle. Utrwal wiedzę przydatną przy kolejnych decyzjach w modelu użytkownika projektu.

## Jak pracować

1. **Ustal zadanie użytkownika metodą Jobs to Be Done.** Opisz konkretną sytuację, oczekiwany postęp i jego znaczenie. Pomocny zapis to „Kiedy [sytuacja], chcę [osiągnąć wynik], żeby [uzyskać korzyść]”. Sprawdź, jak użytkownik radzi sobie dzisiaj, co go spowalnia i po czym poznaje sukces. Uwzględnij zaufanie, poczucie kontroli lub współpracę z innymi, jeśli wpływają na jego decyzje.
2. **Pracuj metodą Design Thinking.** Poznaj sytuację użytkownika, nazwij problem jego językiem, rozważ różne rozwiązania, przygotuj najprostszy prototyp i sprawdź go na konkretnej ścieżce. Zacznij od etapu odpowiadającego obecnej niewiadomej. Przy review prototypem może być już działający podgląd. Jeśli próba zmieni rozumienie problemu, wróć do jego sformułowania.
3. **Przejdź ścieżkę z perspektywy użytkownika.** Zacznij w miejscu, w którym rzeczywiście podejmuje zadanie. Sprawdź, czy znajdzie właściwą akcję, przewidzi jej skutek i rozpozna zakończenie. Jeśli znaczenie ma czekanie, błąd lub niepewny wynik, sprawdź też, czy użytkownik wie, co już się stało, co może zrobić dalej i czy zachowa rozpoczętą pracę. Uwzględnij język, sposób obsługi i dostępność w sytuacji, której dotyczy zadanie.
4. **Sprawdź, co użytkownik sam zrozumie.** Gdy to możliwe, daj mu realistyczne zadanie i obserwuj, co zrobi bez wskazywania drogi. Zapisz moment zawahania, błędną interpretację albo skutek, którego się spodziewał. Samodzielne przejście ścieżki przez agenta może dać użyteczny trop. Zapisz wtedy wniosek jako hipotezę i wskaż, jaka obserwacja z udziałem użytkownika ją rozstrzygnie.

## Model użytkownika w dokumentacji

Przed pracą odczytaj istniejący model użytkownika i ścieżkę związaną z zadaniem. Jeśli projekt nie ma modelu, a ustalenia przydadzą się przy kolejnych decyzjach, załóż krótki dokument w jego dokumentacji produktowej, np. `docs/design/user-model.md`. Zachowaj konwencję repozytorium i wskaż dokument w jego mapie dokumentacji.

Na wzór VSone zapisuj w modelu, kto korzysta z produktu, w jakich sytuacjach, jakie zadania chce wykonać, czego oczekuje od informacji zwrotnej i co daje mu podstawę do zaufania wynikowi. Przy istotnym ustaleniu wskaż, czy pochodzi z obserwacji, deklaracji użytkownika czy hipotezy. Aktualizuj model, gdy nowe dowody zmieniają rozumienie użytkownika, także wtedy, gdy podważają wcześniejsze ustalenie.

Osobną ścieżkę opisz, gdy będzie potrzebna przy kolejnych zmianach lub odbiorach. Zapisz intencję, punkt wejścia, zwykły przebieg, widoczny rezultat i sposób odzyskania kontroli. Bieżące ustalenia wykonawcze i kryteria odbioru zapisz w kontrakcie zadania.

## Wynik

Podaj zadanie użytkownika, badaną ścieżkę i moment, w którym doświadczenie pomaga albo przeszkadza w osiągnięciu celu. Wskaż dowód lub brakującą obserwację oraz najmniejszą zmianę albo próbę, którą warto wykonać dalej. Jeśli ustalenie zmienia model użytkownika lub opisaną ścieżkę, wskaż, co zaktualizowano w dokumentacji.
