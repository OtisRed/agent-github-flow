---
name: perspektywy
description: Dobieraj karty do konkretnego pytania o decyzję lub zmianę w oprogramowaniu. Użyj przy istotnej niewiadomej lub na prośbę użytkownika, np. w projektowaniu, analizie ryzyka, ocenie jakości kodu, wydajności lub UX. Przy rutynowym review stosuj zwykły proces projektu.
---

# Perspektywy

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

Stosuj zasady projektu. Gdy zwykłe sprawdzenie i Devil's Advocate (DA) rozstrzygają istotną niewiadomą, zakończ zwykłe review. Gdy pytanie pozostaje otwarte albo użytkownik prosi o perspektywę, nazwij decyzję, dostępne dowody i jedno pytanie.

Otwórz kartę, która najlepiej pasuje do pytania.

| Pytanie | Karta |
| --- | --- |
| Jak zbudować spójny system i podzielić odpowiedzialność między moduły? | [Architektura](references/architecture.md) |
| Co obiecujemy odbiorcy i jaki dowód rozstrzyga odbiór? | [Kontrakt](references/contract.md) |
| Co trzeba chronić i na jakich warunkach wolno wykonać operację? | [Bezpieczeństwo](references/safety.md) |
| Jaka pomijana ścieżka lub kolejność zdarzeń może podważyć założenie? | [Chaos](references/chaos.md) |
| Co sprawia, że proponowana zmiana wydaje się konieczna, i jak to sprawdzić? | [Jester](references/jester.md) |
| Czy dowody już wystarczą, albo czy inna droga pozwoli szybciej osiągnąć wynik? | [Braveheart](references/braveheart.md) |
| Jaki powtarzalny koszt poniesiemy po wdrożeniu? | [Utrzymanie](references/maintenance.md) |
| Co ogranicza czas odpowiedzi, przepustowość lub zużycie zasobów pod obciążeniem? | [Wydajność](references/performance.md) |
| Jak czytelny jest ten kod i jak bezpiecznie wykonać następną prawdopodobną zmianę? | [Koneser](references/code-connoisseur.md) |
| Co użytkownik chce osiągnąć i gdzie jego ścieżka traci czytelność lub kontrolę? | [UX](references/ux.md) |

Dobierz drugą kartę, jeśli rozstrzyga osobne istotne pytanie, które może zmienić decyzję. Odpowiedzialności, kryteria odbioru i zabezpieczenia wynikają z kontraktu projektu.

Zapisz pytanie, ustalenie, dowód albo brakującą obserwację oraz następne działanie. Prowadzący odpowiada za decyzję. Użycie karty w tej samej sesji nie spełnia wymogu drugiego niezależnego review.

## Host tools

The entry-point sampler requires the sibling github-flow skill in the same skills directory. The shared [resolver](../github-flow/scripts/host-tools.mjs) uses system installations of Git on Windows (Program Files on C:) and Linux (/usr/bin or /usr/local/bin). If a required tool is absent, report tool-unavailable and check its installation. Do not select binaries from the working directory or PATH.
