# Katalog skilli AGF

Źródłem wydań jest katalog `skills/` na gałęzi `main`. Do edycji użyj worktree zadania i skieruj PR do `smoke`. Do zwykłej pracy używaj opublikowanej wersji z `main`.

Na Windows osobny checkout katalogu może śledzić tylko wybrane pakiety przez `git sparse-checkout add skills/<nazwa>`. W katalogu `C:\Offline\Umiejętności` umieść dowiązanie katalogowe `<nazwa>` do `skills/<nazwa>` w tym checkoutcie. Dla każdego klienta utwórz dowiązanie z jego katalogu skilli do tego samego katalogu w Offline. Przed zastąpieniem obecnego katalogu porównaj pliki i zachowaj lokalne ustawienia poza ścieżkami wykrywania skilli.

Aktualizuj czysty checkout katalogu poleceniem `git pull --ff-only` na `main`. Po zmianie sprawdź pełny commit checkoutu, cel dowiązań oraz wykrycie skilla w świeżej sesji klienta. Prawidłowe dowiązanie potwierdza dostęp do plików. Użycie skilla może wymagać osobnej weryfikacji narzędzi, integracji i sposobu wykrywania w konkretnym kliencie.

Pakiet obejmuje instrukcję, potrzebne referencje, skrypty i licencje. Dane dostępowe, ustawienia prywatne oraz kopie robocze trzymaj poza repozytorium i katalogami wykrywania. Kurator dysku, Todoist, Moodle i aktualności UEP wskazują w referencjach opcjonalne pliki lokalne. Komentarze DOCX pobierają podpis z lokalnych ustawień lub od użytkownika. Skill badawczy SEcosystem pobiera dostęp z delegacji i korzysta z dokumentacji właściwej wersji Panelu.

## Skille utrzymywane lokalnie

| Skill | Zastosowanie | Gdzie szukać |
| --- | --- | --- |
| `mikrus-operations` | Diagnostyka VPS Mikr.us, obsługa usług, PostgreSQL, wdrożeń i kopii zapasowych. | `mikrus-operations/SKILL.md` w lokalnej bibliotece skilli operatora. |

Prywatną instalację tego skilla utrzymuje operator środowiska. Wpis katalogowy nie wymaga konfiguracji API ani instalowania dodatkowego CLI.
