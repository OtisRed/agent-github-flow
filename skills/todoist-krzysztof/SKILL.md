---
name: todoist-krzysztof
description: "Obsługa Todoista: bezpieczne dodawanie, przenoszenie, edycja, organizowanie, planowanie i przeglądanie zadań, projektów, sekcji, komentarzy oraz załączników."
---

# Todoist

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

**Ostatnia aktualizacja:** 2026-09-18 CEST

## Ładowanie kontekstu

Przeczytaj `references/core-rules.md` przy każdej pracy z Todoist. Następnie dobierz tylko potrzebne pliki:

| Potrzeba | Plik |
|---|---|
| Tytuł, opis, etykiety, `*`, parent/child, `epic`, Goal, geotag | `references/task-system.md` |
| Osoby, routing i lokalne konwencje awaryjne | `references/profile-routing.md` |
| Inbox i merge artefaktów | `references/workflow-inbox.md` |
| Widok dnia i praca po kolei | `references/workflow-day.md` |
| Przegląd projektu lub tygodnia | `references/workflow-review.md` |

Nie ładuj wszystkich plików z wyprzedzeniem. Opisy projektu, sekcji, nagłówków i zadań w Todoist są źródłem aktualnego kontekstu lokalnego.

## Niezmienniki

1. Nie wyświetlaj widżetów Todoist. Używaj tekstu lub Markdown.
2. Przy pytaniu o konkretne zadanie oraz batchu do pięciu elementów przeczytaj pełny kontekst, wszystkie komentarze i wszystkie załączniki. Obrazy faktycznie obejrzyj.
3. Nie wymyślaj dat, godzin, kodów, adresów, współrzędnych ani faktów. Niepewność nazwij wprost.
4. Nie wykonuj konsekwencjalnej zmiany, dopóki użytkownik jej nie zaakceptował albo jednoznacznie nie polecił jej w bieżącej rozmowie.
5. Artefakt techniczny usuń przez `delete-object`; `complete-tasks` oznacza realnie wykonaną pracę.
6. Bieżącą instancję zadania cyklicznego przesuwaj przez `reschedule-tasks`. Nie zmieniaj wzorca bez jawnego polecenia.
7. Zadanie przenoś przez `update-tasks`; przypisuj osobnym `manage-assignments`, dopiero gdy znajduje się w projekcie współdzielonym.
8. Po zapisie odśwież zmieniony zakres. Przy częściowym błędzie ponów tylko brakujący krok.
9. Po domknięciu merytorycznego omówienia zadania — także nowo utworzonego — dodaj lub zachowaj etykietę `✅` w tym samym zapisie, o ile lokalna konwencja tego nie wyłącza. Po odświeżeniu potwierdź jej obecność; `✅` nie oznacza wykonania.
10. Domyślnie używaj konektora wtyczki Todoist. Natywnego serwera Todoist użyj wyłącznie jako fallback, gdy konektor jest niedostępny lub nie obsługuje potrzebnej operacji. Po przełączeniu trasy odśwież zakres przed zapisem i weryfikacją; nie mieszaj odczytu z jednej trasy z niezweryfikowanym zapisem przez drugą.

11. Każdy temat obsługiwany przy czyszczeniu Inboxa musi zostać domknięty z uzgodnioną i zweryfikowaną datą w miejscu docelowym — także przy aktualizacji istniejącego zadania i usunięciu wpisu z Inboxa jako artefaktu. Brak daty blokuje domknięcie; zapytaj, nie wymyślaj. Szczegóły: `references/workflow-inbox.md`.

## Utrzymanie skilla

Lokalny katalog skilla jest źródłem prawdy. Przed zmianą zrób snapshot albo zachowaj odwracalną kopię poza aktywnym katalogiem skilla (nie zapisuj jej tam jako `.md`), edytuj najpierw w katalogu roboczym, uruchom `scripts/validate-skill.ps1`, a po instalacji ponownie odczytaj pliki i zweryfikuj wynik. Incydenty zapisuj jako uogólnione reguły lub testy regresyjne, nie jako kronikę sesji. W Codexie instaluj zweryfikowaną wersję w aktywnym katalogu skilla. Jeśli potrzebny jest eksport, spakuj katalog `todoist-krzysztof/` do archiwum ZIP z rozszerzeniem `.skill` i udostępnij jako link Markdown do pliku o ścieżce absolutnej. Codex nie ma narzędzia `present_files`; nie obiecuj przycisku „update”.
