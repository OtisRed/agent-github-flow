# Mapa dokumentacji

- [Próba v17 dla pojedynczego repozytorium](decision/PILOT-PL.md) — różnice względem v10, test wydania i ograniczenia powrotu.

- [Mapa src i testów AGF](docs/source-map.md) — odpowiedzialność pakietów, polecenia i scenariusze uruchamiane przez CI.

- [Historyczna promocja przed rejestrem wdrożeń](docs/deployment-historical.md) — jawne, wąskie rozliczenie rzeczywistej historii bez odtwarzania potwierdzenia.

- [Retencja wydań aplikacji](docs/release-retention.md) — wspólna reguła i uruchamianie po potwierdzonym wdrożeniu.

- [Admission PR na Mikrusie](docs/pr-admission.md) — check, testy, automatyczne scalanie i powrót.
- [Przyjmowanie Dependabota](docs/dependabot-intake.md) — wspólny intake, migracja i odzyskanie po przerwaniu.


- [Standard i ustalone zasady](docs/standard.md) — uzgodnienia, zakres pierwszej wersji i otwarte decyzje.
- [Profil kontrolera](docs/controller-deployment-profile.md) i [wykonawca wdrożeń AGF](docs/controller-deployment-executor.md) — uruchomienie, weryfikacja SHA i odzyskiwanie.
- [Bootstrap AGF](docs/bootstrap.md) — zapis historyczny pierwszego uruchomienia.
- [Onboarding nowego i istniejącego projektu](skills/github-flow/references/mvp-onboarding.md) — kolejność setupu, bezpieczne przełączenie i dowody działania.
- [Format przekazania FLOW](docs/flow.md) — składnia i granice parsera.
- [README](README.md) — cel i stan projektu.
- [AGENTS.md](AGENTS.md) — instrukcje pracy w tym repozytorium.
- [CI repozytorium](docs/ci.md) — zakres kontroli, bootstrap i odzyskiwanie.
- [Warianty centralnego kontrolera](docs/controller-runtime-options.md) — porównanie Actions i Mikrusa, wybrany kierunek oraz otwarte decyzje.
- [Model kolejki webhooków](docs/webhook-ingress.md) — odłączony odbiór, tożsamość dostawy i granice bezpieczeństwa.
- [Odczytowe połączenie kolejki z kontrolerem](docs/ingress-controller-observation.md) — syntetyczna integracja i jej granice.
- [Roboczy import sygnałów dla workera](docs/worker-import-draft.md) — zakres częściowej implementacji #81 i otwarte warunki.
- [Prywatny magazyn MVP](docs/mvp-store.md) — uproszczony kierunek SQLite, zakres przygotowanego kodu i pozostałe warunki wdrożenia.
- [Decyzja kontrolera MVP](docs/mvp-decision.md) — reguły jednego issue i granice odłączonego modelu.
- [Pakiet kontrolera](src/agf/controller/) — start usługi, HTTP i intake webhooków, harmonogram uzgadniania oraz kolejka SQLite.
- [Usługa MVP](docs/mvp-service.md) — konfiguracja, granice poświadczeń i warunki wdrożenia.
- [Transport GitHuba](src/agf/github/transport.py) i [odczyt kart done](src/agf/github/projects.py) — pojedyncze żądanie, wspólne limity i spójność stron Projectu.
- [Mapa modułów promocji](docs/promotion-modules.md) — punkty wejścia, testy i polecenia operatora.
- [Nocna promocja](docs/nightly-promotion.md) — kolejka zamkniętych zmian, warunki scalenia i ograniczenia.
- [Prototyp koordynacji wdrożeń](docs/deployment-prototype-189.md) — odłączony stan, wykonawca i blokada promocji; bez wdrożenia produkcyjnego.
- [Preflight wykonawcy na Mikrusie](docs/preflight-mikrus-wykonawca-189.md) — sprawdzony stan hosta i warunki przygotowania wdrożenia.
- [Roboczy przegląd wdrożenia](docs/review-wdrozenia-189-56.md) — wykryte blokady i zakres dowodów przed finalnym review.

- [Odzyskanie dostępu kontrolera](docs/credential-recovery.md) — poświadczenia App i Projectów, wymiana oraz ograniczenia odtwarzania.
- [Alerty operacyjne](docs/runtime-alerts.md) — lokalny protokół, konfiguracja i odzyskanie po utracie odpowiedzi.
- [Pakiet wdrożeń](src/agf/deployment/) — harmonogram, rejestr, paczki, wykonawcy i powrót.
- [Wersjonowany wykonawca wdrożeń AGF](docs/controller-deployment-executor.md) — przygotowanie paczki i odzyskiwanie.
- [Lokalny SonarQube](skills/github-flow/references/sonarqube.md) — setup i analiza na żądanie.
- [Serena w Codexie na Windows](docs/serena.md) — wspólna instalacja i potwierdzanie projektu.

- [Katalog współdzielonych agentów](agents/README.md) — źródła profili i lokalizacja w Windows.
- [Katalog współdzielonych skilli](skills/README.md) — źródło wydań, instalacja oraz prywatne dodatki.
- [Inwentarz narzędzi VS Code Copilot](docs/copilot-tool-inventory.md) — migawka i sposób porównywania prób.
- [Profil wydania PostgreSQL AGF i powrót do SQLite](docs/controller-postgres-release.md) dla pilota SEcosystem-Next.
