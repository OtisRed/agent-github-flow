# Model zadania

## Priorytet i obciążenie

Priorytet oznacza porę wykonania, nie ważność:

| Priorytet | Znaczenie |
|---|---|
| P1 | rano lub pierwsza kolejność dnia |
| P2 | popołudnie |
| P3 | wieczór |
| P4 | bez określonej pory |

Nie dodawaj konkretnej godziny bez źródła lub polecenia użytkownika.

Rozmiary realnej pracy:

| Rozmiar | Orientacja | Punkty |
|---|---|---:|
| XS | do kilku minut | 1 |
| S | krótka czynność | 2 |
| M | średni blok | 5 |
| L | duży blok | 10 |
| XL | pojedyncza praca powyżej około dwóch godzin | 20 |

Roboczy benchmark dnia wynosi 80–100 pkt, ale jest narzędziem kalibracji, nie limitem. Powyżej benchmarku nazwij ryzyko przeciążenia i uwzględnij spotkania, wyjazdy oraz koszt przełączania. Grupuj także po kontekście wykonania: komputer, teren, uczelnia, auto, dom, sprawy rodzinne.

## `epic`, `checklista`, `*` i Goal

`XL` jest rozmiarem pojedynczej pracy wykonawczej. Nie oznacza projektu.

`epic` oznacza wieloetapowy albo wielodniowy parent:

- czysty parent `epic` nie dostaje XS–XL ani etykiety pilności (`ASAP`/`Bieżące`/`później`/`Rutyna`) i wnosi 0 pkt;
- obciążenie liczą operacyjne dzieci z własnymi rozmiarami, datami i priorytetami;
- data parenta oznacza cel zakończenia, nie obciążenie tego dnia;
- jeśli parent zawiera własną pracę, wydziel ją jako dziecko;
- brak jasnego planu uzasadnia `zaplanuj`;
- po dopięciu rozmowy może równocześnie mieć `✅`.

`checklista` oznacza jedno zadanie albo wydarzenie, którego podzadania są wyłącznie zakresem lub pamięcią pomocniczą:

- termin, priorytet, przypisanie i rozmiar należą do parenta;
- dzieci zachowują tytuł i — gdy potrzebny — opis, ale nie dostają własnej daty, etykiet ani wykonawcy; priorytet pozostaje domyślny P4 (API nie ma pustego priorytetu);
- jeżeli pozycja listy wymaga własnego terminu, decyzji, kontaktu lub follow-upu, staje się osobnym zwykłym zadaniem;
- `checklista` opisuje strukturę, nie wykonawcę: zewnętrzne zlecenie może, lecz nie musi, mieć checklistę.

`zlecenie` jest niezależną etykietą semantyczną: oznacza pracę do wykonania przez konkretną osobę lub zewnętrznego wykonawcę.

- nie decyduje o tym, czy zadanie jest zwykłe, `epic`, czy `checklista`;
- nie zależy od obecności podzadań: może oznaczać pojedyncze zlecenie albo parent;
- może współistnieć z `epic` lub `checklista`; w opisie wskaż wykonawcę oraz oczekiwany rezultat lub zakres.

Nagłówek `*` jest nieodhaczalną kategorią, osobą, diagnozą albo rejestrem. Nie ma daty, rozmiaru, pilności ani własnego wyniku. Opisuje kontekst wspólny dla dzieci. Nie zamieniaj go z epikiem.

W backlogu materiałów `*` może też indeksować wspólny temat. Dzieci pozostają osobnymi materiałami z naturalnym tytułem i linkiem w opisie, bez wymuszonego terminu, etykiet ani wniosku; nie zamieniaj ich w `checklista` lub `epic`, dopóki użytkownik nie zleci syntezy albo działania.

Todoist Goal rozważ, gdy temat jest trwałym celem obszarowym, a parent służy wyłącznie jako kontener progresu. Najpierw sprawdź dostępność narzędzi Goal w bieżącej sesji; jeśli ich brak, przedstaw propozycję i nazwij ograniczenie, nie symuluj migracji. Migrację wykonuj odwracalnie: najpierw utwórz Goal i podepnij istniejące zadania, a dopiero po akceptacji spłaszczaj strukturę i kasuj stary parent.

## Etykiety

Każde zwykłe zadanie wykonawcze poza świadomymi rejestrami powinno mieć jeden rozmiar i jedną decyzję pilności. Świadome rejestry: dzieci `checklista`, backlog materiałów pod `*` (oba opisane wyżej), Czytelnia (`profile-routing.md`).

### Pilność

Pilność rośnie w kolejności: `Rutyna` (nawyk lub prawdziwy cykl; nie dodawaj jej do zwykłego follow-upu) < `później` (świadome „nie teraz”, bez alarmu — szczegóły interakcji z deadline’em w sekcji „Terminy, deadline i rejestry”) < `Bieżące` (temat żywy, obsługiwany normalnie) < `ASAP` (zwłoka ma realne konsekwencje albo blokuje inne działania).

### Pozostałe

- `fokus` — kontrakt tygodniowy dla maksymalnie trzech nierutynowych zadań; dodanie czwartego wymaga zdjęcia innego.
- `zalega` — heurystyka zapomnianego zadania, nie kara za brak rozmiaru czystego epika.
- `czeka` — blokada zewnętrzna; opis wskazuje na co czekamy i warunek powrotu.
- `terenowe` — wymaga wyjścia z domu; piwnica własnego budynku nie wystarcza.
- `zaplanuj` i `Zbadaj` oba sygnalizują brak gotowości wykonawczej, ale co innego jej brakuje: `zaplanuj` — rozłożenia w czasie (rozbicie na kroki, dedykowany czas); `Zbadaj` — wiedzy (wyszukanie lub sprawdzenie informacji: dostępność, oferta, termin). Żadna nie służy samej niezdecydowanej preferencji — ta zostaje bez etykiety, z opisem czego brakuje.
- `follow-up` — wymaga ponownego kontaktu albo decyzji po wyniku wcześniejszego kroku.
- `✅` — rozmowa o zadaniu została domknięta; nie oznacza wykonania ani idealnej jakości.
- `zrób-listę` — wyłącznie jawny wyzwalacz właściwej automatyzacji.
- `google`, `microsoft`, `onenote` i `✅_streak` — znaczniki automatyczne; nie dodawaj i nie kasuj ich ręcznie bez konkretnej przyczyny.

## Tytuł i opis

- Stosuj naturalny polski imperatyw, chyba że lokalny opis projektu lub sekcji definiuje rejestr albo listę produktów.
- Tytuł nie może być samym URL-em.
- Konkretna data, godzina i reminder należą do pól zadania, nie do tytułu.
- Po zmianie tytułu sprawdź aktualność opisu.
- Nie twórz sztucznego opisu prostemu zadaniu, jeśli tytuł, data, etykiety i miejsce w strukturze wystarczają.
- Opis ogranicz do celu, trwałych ograniczeń i kryterium sukcesu, gdy jest konieczne do zrozumienia zadania lub jego domknięcia. Nie dopisuj tej formułki do prostych czynności, materiałów, checklist ani rutyn, których tytuł i struktura wystarczają. Research, cenniki, warianty, screeny, wyniki, szczegóły kontaktu i bieżący przebieg zapisuj w osobnych komentarzach. Promuj je do opisu tylko na wyraźne polecenie użytkownika albo gdy bez nich zadanie byłoby niejednoznaczne.
- Fakty zewnętrzne zapisuj wyłącznie jako potwierdzone; resztę oznacz `do weryfikacji`.
- Linki do galerii, hasła, kody odbioru i numery przesyłek domyślnie trzymaj w komentarzu; do opisu wpisuj je tylko na wyraźne polecenie. Nie powtarzaj ich w czacie bez potrzeby.

## Promocja kontekstu

- Jednorazowa aktualizacja lub dowód pozostaje w komentarzu.
- Z komentarza lub obrazu promuj do opisu wyłącznie stabilną informację konieczną do zrozumienia zadania; szczegół potrzebny przy pojedynczym wykonaniu pozostaje w komentarzu.
- Kontekst wspólny dla dzieci trafia do opisu parenta albo `*`.
- Reguła całej sekcji trafia do opisu sekcji.
- Reguła całego projektu trafia do opisu projektu.
- Dopiero stabilna reguła wieloprojektowa trafia do skilla.

## Parent, dzieci i prerekwizyty

- Parent ma reprezentować cel lub większy temat; dzieci są konkretnymi krokami.
- W `epic` dzieci są samodzielnymi krokami. W `checklista` dzieci są zakresem parenta, nie osobnymi zadaniami wykonawczymi. `zlecenie` może występować w obu strukturach albo bez podzadań.
- Dziecko z własną wcześniejszą datą pokazuj samodzielnie w widoku dnia i tygodnia.
- Nie ukrywaj przygotowania wyłącznie w opisie wydarzenia; utwórz dziecko z wcześniejszym terminem.
- Zadania dwuetapowe, np. zamówienie i odbiór, wymagają osobnych kroków.
- Gdy parent traci funkcję spinacza i pozostaje jedna czynność, zaproponuj fuzję po zachowaniu opisu i historii.
- Gdy epic rozpada się na dwa lub więcej w pełni niezależnych epików-dzieci — każdy z własnymi krokami, bez wspólnej sekwencji ani wspólnego celu końcowego — zaproponuj wyciągnięcie ich na płasko zamiast trzymania pod wrapperem bez własnej funkcji; wykonaj dopiero w zatwierdzonym zakresie, po zachowaniu istotnego kontekstu wrappera.
- Mała checklista techniczna może być poziomem wnuków P4 bez etykiet, dopóki jej punkt nie staje się samodzielnym krokiem.

## Follow-up, `czeka` i backup

- Najniższe konkretne zadanie kontaktowe dostaje `follow-up`; parent tylko jeśli sam jest rozmową lub przypomnieniem.
- Auto-follow-up po ukończeniu traktuj jako szkic. Przeczytaj zadanie źródłowe i wynik, zanim go zaplanujesz.
- Opis follow-upu mówi, jaki rezultat kontaktu i jaki kolejny krok mają powstać.
- Przy `czeka` zapisz osobę lub zdarzenie, na które czekamy, oraz warunek powrotu.
- Plan awaryjny opisz jako backup i podepnij razem z głównym wariantem pod wspólny cel.

## Terminy, deadline i rejestry

- Termin wykonania i data graniczna to różne pola. Ważność kuponu, polisy, rezerwacji lub inna granica wynikająca z faktu zewnętrznego jest twardym deadline’em; zwykłe `due` ustawiaj tylko, gdy planujemy działanie konkretnego dnia.
- W pozostałym zadaniu z `później` deadline może oznaczać miękką datę powrotu na agendę, nie termin wykonania. Jeśli potrzebne są jednocześnie granica zewnętrzna i wcześniejszy powrót, zapytaj o decyzję — Todoist ma jedno pole deadline.
- Przy tworzeniu lub merytorycznym przeglądzie zadania z `później` bez deadline’u zapytaj, kiedy ma wrócić na agendę. Nie pytaj przy samym wydruku ani po wyraźnej decyzji „później bez daty”; nigdy nie wymyślaj daty.
- Gdy otwarte zadanie z `później` ma deadline w kolejnym tygodniu, zapytaj o pierwszy krok albo decyzję: zaplanować, odroczyć z nową datą powrotu, wykorzystać lub usunąć. Dla epika pytaj o pierwsze dziecko; przy `czeka` tylko wtedy, gdy uzasadniony jest follow-up.
- Przeszłe zdarzenie zapisuj jako rejestr historii, nie jako przyszłe zadanie.
- Jeśli data historyczna nie jest potwierdzona, wpisz `do uzupełnienia`; nie przedstawiaj najstarszego śladu jako pewnej daty.
- Opis zadania cyklicznego ma pozostać prawdziwy w kolejnych cyklach. Jednorazowe zaległości zapisuj osobno.

## Geotag

Zadanie wymagające wizyty w konkretnym miejscu dostaje `terenowe`, zweryfikowany adres w opisie, link do mapy oraz reminder lokalizacyjny `on_enter`, jeśli narzędzie go obsługuje. Współrzędnych nie podawaj z pamięci. Jeśli miejsca nie da się zweryfikować, oznacz je jako wymagające potwierdzenia. Sprawdź godziny otwarcia przed sugestią terminu, ale nie zapisuj ich jako stałej wiedzy skilla.

## Todoist i OneNote

Todoist przechowuje wykonanie, najbliższe kroki, terminy i kryteria sukcesu. OneNote przechowuje długi research, szkice i szersze decyzje. Link do OneNote w opisie jest źródłem prawdy; automatyczna etykieta jest jedynie sygnałem. Nie twórz dodatkowego taska tylko po to, aby przechować abstrakcyjną inspirację bez punktu zaczepienia.
