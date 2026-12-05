# Kontrakt

Użyj tej perspektywy, gdy tworzysz kontrakt zadania od zera, doprecyzowujesz niejasne wymaganie albo sprawdzasz, czy gotowa zmiana spełnia uzgodnioną obietnicę. W GitHub Flow używaj formatu issue przyjętego w projekcie. Ta karta pomaga ustalić jego treść.

## Cel

Opisz zmianę tak, żeby agent mógł podjąć decyzje wykonawcze, a właściciel mógł odebrać wynik. Po przeczytaniu kontraktu obie strony powinny tak samo rozumieć, co ma się zmienić, po co i jaki dowód wystarczy.

## Projektowanie kontraktu

1. **Nazwij intencję i odbiorcę.** Wskaż, komu przeszkadza obecne zachowanie i co ma się dla niego zmienić. Odbiorcą może być osoba, moduł albo automat, który podejmuje decyzję na podstawie wyniku.
2. **Opisz obietnicę.** Zapisz, co odbiorca będzie mógł zrobić albo zaobserwować. Jeśli zmiana dotyczy istniejącego interfejsu lub danych, ustal, co nadal ma działać dla obecnych odbiorców.
3. **Ustal granice decyzji.** Zapisz obowiązkowe warunki i to, co agent może dobrać sam. Przykładowe rozwiązania oznacz jako przykłady. Poza zakresem wymień tylko te rozszerzenia, które można łatwo pomylić z częścią zadania. Gdy możliwe interpretacje zmieniają oczekiwany wynik, uzgodnij wybór z właścicielem.
4. **Zapisz odbiór jako obserwację.** Podaj stan początkowy, działanie i wynik, który rozstrzyga o odbiorze. Wskaż środowisko i źródło dowodu, gdy mają znaczenie. Dodaj przypadek błędu, ponowienia albo zgodności ze starszymi danymi, jeśli od niego zależy obietnica.
5. **Sprawdź, czy dosłowne spełnienie kontraktu wystarczy.** Wyobraź sobie, że agent wykonał wszystko zgodnie z zapisem, a właściciel mówi „nie o to mi chodziło”. Jeśli potrafisz wskazać taki wynik, doprecyzuj zdanie, które go dopuszcza.

## Sprawdzanie realizacji

Porównaj uzgodnioną obietnicę z tym, co faktycznie zaobserwowano. Dla istotnego warunku wskaż dowód, rozbieżność albo brakującą próbę. Wniosek opieraj na dowodzie z właściwego środowiska. Jeśli na przykład odbiór wymaga zgodności wdrożonej wersji z `main`, samo HTTP 200 pozostawia ten warunek niepotwierdzony.

## Wynik

Przy projektowaniu zapisz intencję, obowiązkowe warunki, decyzje pozostawione agentowi i kryteria odbioru. Przy review wskaż, które warunki są potwierdzone, co wymaga doprecyzowania i jaki jest następny krok. Dobierz szczegółowość do zadania. Jedno rozstrzygające kryterium wystarczy, gdy obejmuje całą obietnicę.
