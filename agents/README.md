# Katalog agentów

Tu są wersjonowane źródła współdzielonych profili. Każdy agent ma własny
podfolder. Karta roli, jeśli współdzielą ją różni klienci, jest w role.md.
Profile Codexa i Copilota są w odpowiednich podfolderach codex i copilot.

- review-and-delivery — wspólna karta R&D i dwa profile odczytowe.
- coordinator — karta Koordynatora i profil Copilota z delegowaniem.
- coder — wspólna rola wykonawcza na bazie Codera z VSone, z profilami Codexa i Copilota.
- deep-reviewer, fast-locator, harness-tutor — istniejące profile Codexa.

## Lokalizacja na Windows

C:\Offline\Agenci wskazuje na śledzony katalog agents/ w osobnym, stałym
checkoucie AGF. Branch i wersję sprawdza się w tym checkoucie. Prace
projektowe przechodzą przez zwykły PR AGF. Lokalnego checkoutu profili nie
należy podpinać do aktywnego worktree konkretnego zadania.

Instalacja używa katalogów użytkownika ~/.codex/agents i ~/.copilot/agents.
W lokalnych profilach R&D ścieżka do karty wskazuje na
C:/Offline/Agenci/review-and-delivery/role.md. Globalny identyfikator
agf-reviewer-offline zachowuje zgodność z dotychczasową instalacją.
W Copilot CLI może być potrzebne --add-dir dla katalogu karty. VS Code
może poprosić o zgodę na odczyt pliku spoza workspace.

Instrukcje konkretnego produktu pozostają w jego repozytorium. Katalog
współdzielony nie zawiera poświadczeń, ustawień pojedynczego stanowiska,
tymczasowych prób ani perspektyw skilla expert-panel (#358).
