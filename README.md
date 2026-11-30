# Agent GitHub Flow

AGF obsługuje wspólny proces GitHub od issue i tablicy po integrację oraz promocję. Centralny kontroler na Mikrusie używa GitHub App i prywatnej bazy SQLite. Repozytoria zachowują własne testy, środowiska i decyzje o odbiorze.

- [Mapa dokumentacji](docs.md) i [instrukcje dla agentów](AGENTS.md) opisują, od czego zacząć.
- [Skill GitHub Flow](skills/github-flow/SKILL.md) zawiera kontrakt pracy, onboarding i diagnostykę. Bieżący rejestr projektów i tryby promocji odczytuj z konfiguracji kontrolera oraz GitHuba.
- Kod kontrolera jest w src, konfiguracja usług w deploy, narzędzia operatora w scripts, a testy kontrolera w tests. Materiały prób znajdują się w spikes.
- [Profil AGF](agf-deployment.json) opisuje smoke i main. [Instrukcja](docs/controller-deployment-profile.md) wskazuje, jak potwierdzić działające wydanie.

Poświadczenia, prywatna konfiguracja i kopie SQLite pozostają poza repozytorium.
