# Agent GitHub Flow — instrukcje repozytorium

Przed istotną pracą przeczytaj ten plik, `CLAUDE.md`, jeśli istnieje, oraz `docs.md`. Sprawdź aktualny stan repozytorium i właściwe issue, zanim uznasz zadanie za gotowe. Zachowuj niezwiązane zmiany.

AGF korzysta ze [wspólnego skilla](skills/github-flow/SKILL.md) i jego [kontraktu](skills/github-flow/references/contract.md). Kontroler na Mikrusie obsługuje tablicę, admission i promocję zgodnie z bieżącą konfiguracją.

Zaczynaj od aktualnego issue i izolowanej gałęzi od świeżego `smoke`. Otwórz draft PR do `smoke` z jednym `Refs #N`. Przed admission zapisz review bieżącego SHA z DA. Po integracji przeprowadź wspólny smoke i zamknij issue po decyzji właściciela.

AGF korzysta z [promocji wybiórczej](docs/nightly-promotion.md). Sprawdź tryb, wynik promocji i działające wydanie osobno. Od początku używaj [komendy zadania](skills/github-flow/references/worktrees.md#one-entry-point) i rejestruj PR. Po odbiorze wykonaj [procedurę worktree](skills/github-flow/references/worktrees.md) i zapisz wynik lub konkretną blokadę.

Nie publikuj sekretów, tokenów, kluczy ani prywatnych danych projektów. Zmiany wykonuj proporcjonalnie do zakresu i raportuj rzeczywiste wyniki weryfikacji.

Profil wdrożenia AGF opisuje [agf-deployment.json](agf-deployment.json). [Instrukcja kontrolera](docs/controller-deployment-profile.md) opisuje izolowany smoke na żądanie na Mikrusie oraz weryfikację pełnego SHA działającego main.
