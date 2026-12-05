# Katalog agentów

Tu są wersjonowane źródła współdzielonych profili. Każdy agent ma własny
podfolder. Karta roli, jeśli współdzielą ją różni klienci, jest w role.md.
Profile Codexa i Copilota są w odpowiednich podfolderach codex i copilot.

- R&D — wspólna karta R&D i dwa profile odczytowe.
- Koordynator — wspólna karta oraz profile Codexa i Copilota z delegowaniem.
- Sekretarz — wspólna karta oraz profile Codexa i Copilota do pracy z Todoist i OneNote.
- Bibliotekarz — wspólna karta oraz profile Codexa i Copilota do odczytu Scite i Zotero.
- coder — wspólna rola wykonawcza na bazie Codera z VSone, z profilami Codexa i Copilota.
- Scout — odczytowe rozpoznanie kontekstu na bazie Context Scouta z VSone, z profilami Codexa i Copilota.
- Triage — odczytowa ocena gotowości, blokad i kolejności prac, z profilami Codexa i Copilota.
- Designer — opracowanie kontraktu i decyzji właściciela, z odczytowymi profilami Codexa i Copilota.
- Smoker — ocena dowodów odbioru, wersji i środowiska, z odczytowymi profilami Codexa i Copilota.
- Debugger — diagnoza i weryfikacja ograniczonych napraw, z profilami Codexa i Copilota.
- QA — jakość kodu i testów oraz poprawki jakościowe, z profilami Codexa i Copilota.
- Spiker — ograniczone próby wykonalności, z profilami Codexa i Copilota.
- Harness — instrukcje i mechanizmy agentowe, z profilami Codexa i Copilota oraz metodą harness-management.
- SEcosystem — badania i niezależna recenzja w Panelu przez MCP, z profilami Codexa i Copilota.
- deep-reviewer — istniejący profil Codexa.

## Lokalizacja na Windows

C:\Offline\Agenci wskazuje na śledzony katalog agents/ w osobnym, stałym
checkoucie AGF. Branch i wersję sprawdza się w tym checkoucie. Prace
projektowe przechodzą przez zwykły PR AGF. Lokalnego checkoutu profili nie
należy podpinać do aktywnego worktree konkretnego zadania.

Instalacja używa katalogów użytkownika ~/.codex/agents i ~/.copilot/agents.
W lokalnych profilach R&D ścieżka do karty wskazuje na
C:/Offline/Agenci/R&D/role.md. Identyfikator profilu w obu klientach to R&D.
W Copilot CLI może być potrzebne --add-dir dla katalogu karty. VS Code
może poprosić o zgodę na odczyt pliku spoza workspace.

Instrukcje konkretnego produktu pozostają w jego repozytorium. Katalog
współdzielony nie zawiera poświadczeń, ustawień pojedynczego stanowiska,
tymczasowych prób ani perspektyw skilla expert-panel (#358).
