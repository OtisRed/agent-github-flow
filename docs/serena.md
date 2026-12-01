# Serena w Codexie na Windows

Serena daje agentowi nawigację po symbolach kodu. Wspólny serwer MCP
działa lokalnie. Instalacja, cache i logi pozostają na komputerze.

## Uruchom serwer i sprawdź połączenie

1. Na stanowisku z istniejącą instalacją sprawdź zadanie Windows
   `Codex-Serena-MCP`. Jeżeli jest zatrzymane i chcesz rozpocząć pracę,
   uruchom je poleceniem `Start-ScheduledTask -TaskName Codex-Serena-MCP`.
   Na tym stanowisku program jest w `C:\Offline\Narzędzia\Serena`.
2. Gdy nie ma jeszcze instalacji, skorzystaj z dokumentacji Sereny.
   Wybierz uruchomienie lokalnego serwera w kontekście Codex i transport
   Streamable HTTP. Nasłuch ogranicz do pętli zwrotnej. Zapisz lokalną
   ścieżkę programu, port i sposób uruchomienia razem z instalacją.
3. W profilu Codexa sprawdź jeden wpis o nazwie `serena`. Przykład
   dla istniejącego lokalnego endpointu:

   ```toml
   [mcp_servers.serena]
   url = "http://127.0.0.1:9121/mcp"
   ```

4. Po zmianie wpisu otwórz nową sesję lub ponownie połącz klienta z MCP.
   Sprawdź, czy chat widzi narzędzia Sereny. Działający port potwierdza
   nasłuch, a dostępne narzędzia potwierdzają połączenie klienta.

## Podłącz repozytorium lub worktree

Sprawdź ścieżkę checkoutu i obecność pliku projektu:

```powershell
$repo = git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) { throw 'Uruchom polecenie z checkoutu Git.' }
$config = Join-Path $repo '.serena/project.yml'
if (!(Test-Path -LiteralPath $config -PathType Leaf)) {
    serena project create $repo
    if ($LASTEXITCODE -ne 0) { throw 'Tworzenie konfiguracji Sereny nie powiodło się.' }
}
```

Dla istniejącego pliku przejdź od razu do aktywacji. Gdy Serena proponuje
języki, wybierz języki używane przez projekt. Przejrzyj wygenerowaną
konfigurację przed jej ewentualnym dodaniem do Git.

## Sprawdź właściwy projekt

1. Ustal pełną ścieżkę checkoutu bieżącego czatu, na przykład przez
   `git rev-parse --show-toplevel`. Dla worktree użyj jego ścieżki.
2. Wywołaj `activate_project` z tą ścieżką. Potwierdź ścieżkę
   z odpowiedzi aktywacji i bieżący projekt przez `get_current_config`.
3. Odczytaj znany symbol z przewidywanego pliku przez `find_symbol`
   i sprawdź ścieżkę zwróconego pliku. Zapisz projekt, rodzaj próby
   i wynik. Nowa sesja protokołu MCP oraz odkrycie narzędzia przez
   świeży chat Codexa są dwoma osobnymi dowodami.
4. Przy przejściu między repozytoriami powtórz sprawdzenie. Przy
   równoległej pracy z jednym serwerem drugi chat może zmienić aktywny
   projekt. Przed zapisem potwierdź go ponownie. Gdy kilka sesji regularnie
   przełącza sobie projekt, użyj osobnych procesów związanych z checkoutami.

Plik `.serena/project.yml` opisuje konkretne repozytorium i należy do jego
właściciela. Projekt może przechowywać uzgodnioną konfigurację w Git.
Dane stanowiska, indeksy i pamięci pozostają lokalne. Przy rozbieżności
ścieżki wstrzymaj operacje na kodzie, ustal właściwy checkout i ponów próbę.

[Klienci MCP, instalacja i podłączenie Sereny](https://oraios.github.io/serena/02-usage/030_clients.html) ·
[Konfiguracja Sereny](https://oraios.github.io/serena/02-usage/050_configuration.html)
