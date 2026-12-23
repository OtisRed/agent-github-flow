---
name: docx-komentarze
description: Szybko odczytuj i wykonuj instrukcje z komentarzy Word DOCX oraz dodawaj komentarze redakcyjne. Używaj przy pracy nad komentarzami w dokumentach.
---

# Komentarze w DOCX

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

- „Guest user” to robocze instrukcje użytkownika. Po wykonaniu można je usunąć. Weryfikuj treść zapisanego dokumentu, bo komentarz może jeszcze nie być opublikowany albo zapisany.
- Komentarze użytkownika to baza wiedzy do rozmowy i redakcji. Zachowuj je, chyba że użytkownik poleci inaczej.
- Dla nowych komentarzy dodaj do planu pola `author` i `initials`. Użyj podpisu z lokalnego pliku `C:\Offline\Umiejętności\Komentarze DOCX\autor.json` lub z polecenia użytkownika. Jeśli brakuje podpisu, ustal go przed zapisem. Każdy akapit komentarza ma postać `TYTUŁ: treść`. Tytuł zapisuj wielkimi literami. Kolejne akapity oddzielaj pustym akapitem (podwójny Enter). Zachowuj sens przenoszonych notatek.
- Komentarz podsumowujący cały akapit przypinaj do całego akapitu i zawsze formułuj w trzech częściach, oddzielonych pustymi akapitami: `QUESTION: ...` — na jakie pytanie lub pytania odpowiada akapit; `ANSWER: ...` — jak na nie odpowiada; `RATIONALE: ...` — jaką funkcję pełni w relacji do całej sekcji.
- Komentarze do nagłówków i całych akapitów służą streszczeniu obecnej treści i jej funkcji; przy podsumowaniu sekcji stosuj `SUMMARY: ...` oraz osobne `ARGUMENT 1: ...`, `ARGUMENT 2: ...` itd., każdy oddzielony pustym akapitem. Liczbę argumentów dostosuj do polecenia i materiału.
- Uwagi redakcyjne, decyzje do podjęcia i pomysły na rozwinięcie przypinaj do konkretnych fragmentów, których dotyczą; zachowuj ich sens przy przenoszeniu i odróżniaj je od podsumowań. Gdy użytkownik prosi o warianty albo odpowiedź, korzystaj z odpowiedzi w istniejącym wątku; pozostaw pytanie i odpowiedź do dalszej decyzji. Jednoznaczne instrukcje wykonuj, a wykonane prompty usuwaj.
- Używaj `scripts/comments.py` do odczytu komentarzy i wykonywania prostych, jednoznacznie wskazanych przenosin lub dodania komentarza. Najpierw uruchom `list PLIK.docx`. Przygotuj plan JSON i uruchom `apply PLIK.docx PLAN.json --out WYNIK.docx`. Format planu opisuje `--help`. Użyj środowiska Pythona z `lxml`, dostępnego w zależnościach workspace.
- Skrypt tworzy osobny plik wynikowy i kontroluje jednoznaczność fragmentów. Przed zastąpieniem otwartego dokumentu sprawdź, czy źródło nie zmieniło się od odczytu, a potem odczytaj wynik. Rozbudowane operacje wykonuj inną odpowiednią metodą.
- Dla drobnych przenosin kontroluj strukturę komentarzy, kotwice i zachowanie tekstu. Układ sprawdzaj proporcjonalnie do zakresu zmiany. Przy większych przeróbkach lub wersji do udostępnienia wykonaj pełny przegląd wyglądu.
- Odpowiedź w wątku wymaga zarówno wpisu `w15:commentEx` z `paraIdParent` wskazującym ostatni akapit komentarza nadrzędnego, jak i własnych znaczników `commentRangeStart`, `commentRangeEnd` oraz `commentReference` odpowiedzi w tekście. Syncfusion pomija odpowiedzi bez tych znaczników. Sprawdzaj wynik konwerterem wtyczki: odpowiedź powinna znaleźć się w `rc` właściwego komentarza.
