---
name: kurator-dysku
description: "Porządkuj i migruj pliki na laptopie, w OneDrive, na NAS-ie i w folderach projektowych: rozpoznawaj zawartość, wybieraj miejsce, porównuj kopie i weryfikuj zachowanie danych. Używaj przy porządkowaniu i migracjach; nie do samej edycji treści dokumentu."
---

# Kurator dysku

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

Porządkuj według tematu i przyszłego zastosowania pliku. Celem jest mniej zbędnych kopii i łatwe odnalezienie materiału. Nie przenoś bałaganu w całości do nowego archiwum.

Przy wyborze miejsca na Windows sprawdź prywatną mapę `C:\Offline\Umiejętności\Kurator dysku\miejsca-i-wzory.md`, jeśli jest dostępna. Mapa jest wskazówką, nie dowodem aktualnego stanu ani zgodą na migrację. Sprawdź rzeczywiste nazwy i zawartość interesujących folderów. Dla materiałów roboczych bez wskazanego celu wybierz najbliższy istniejący Notes w znanym kontekście lub w jego folderach nadrzędnych; uwzględnij też nazwy numerowane. Bez określonego kontekstu użyj Pobranych. Gdy kontekst jest znany, ale nie ma właściwego Notes, dobierz miejsce na podstawie kontekstu. Wskazane miejsce oraz wymagania techniczne i prywatności mają pierwszeństwo.

## Praca z użytkownikiem

- Domyślnie pracuj małymi paczkami związanych tematycznie plików. Na „co dalej?” sprawdź świeżą zawartość źródła i zaproponuj następną paczkę; nie zaczynaj jej przenosić.
- „Przeanalizuj” oznacza odczyt i rekomendację. „Przenieś” wykonuje wskazaną migrację. „Skasuj” dotyczy uzgodnionych plików. Akceptacja jednoznacznej propozycji wystarcza do wykonania całego jej zakresu; nie pytaj ponownie o to samo.
- Domykaj zatwierdzoną paczkę przed następną: zachowaj i zweryfikuj wybraną wartość w miejscu docelowym, usuń rozliczone artefakty oraz ich zbędne kopie w uzgodnionym zakresie i sprawdź, czy nie zostały ogony, również w archiwach. Nie zostawiaj ich „na później” ani do ponownej analizy. Osobno nazwij materiały nierozstrzygnięte lub zablokowane.
- Gdy propozycja pozostawia kilka wariantów bez wyboru, nie traktuj ogólnej zgody jako zgody na wszystkie. Wykonaj zakres jednoznaczny, a brakującą decyzję nazwij.
- Pokazuj krótką listę numerowaną: co to jest, co wnosi, gdzie powinno trafić i co można usunąć. Przy złożonym wyborze wyjaśnij każdy pomysł osobno.
- Opisuj granice dowodów: znaleziony plik, zgodny hash, porównana treść i działająca konfiguracja to różne ustalenia.

## Schemat folderu

Gdy tworzymy lub aktualizujemy uzgodniony opis sposobu korzystania z folderu, nazywaj go `Schemat folderu.md`. Stosuj krótkie sekcje: **Zawartość** — co tu zbieramy; **Konwencje** — jak porządkujemy i nazywamy pliki; **Uwagi** — inne istotne informacje. Uwagi można pominąć, gdy nie są potrzebne. Szanuj istniejącą dokumentację i konwencje projektu; nie twórz opisów we wszystkich folderach automatycznie ani nie zastępuj nimi `AGENTS.md`.

## Rozpoznanie i wybór miejsca

1. Sprawdź obowiązujące AGENTS.md, CLAUDE.md i docs.md, istniejące `Schemat folderu.md` w źródle, celu i istotnych folderach nadrzędnych oraz stan źródła i celu. Uwzględnij pliki ukryte. Dla konkretnego pliku szukaj najpierw po nazwie, krótkich frazach i prawdopodobnym temacie; unikaj skanowania całego dysku bez potrzeby.
2. Odczytaj treść, nie klasyfikuj wyłącznie po nazwie. Obrazy obejrzyj. PDF odczytaj i obejrzyj właściwe strony; użyj dostępnego skilla PDF, gdy układ lub porównanie wizualne tego wymaga. Nie wyświetlaj w raporcie zbędnych danych osobowych z polis i umów.
3. Rozróżnij dokument źródłowy, produkt finalny, edytowalny materiał, wzór wielokrotnego użytku, notatkę, historyczny wariant i roboczy artefakt. PNG wyrenderowany z PDF zwykle nie jest osobnym dokumentem; może jednak mieć unikatowe adnotacje.
4. Sprawdź istniejący folder tematyczny i jego konwencję. Preferuj właściwy projekt lub sprawę zamiast zbiorczego „Organizacja”, „Różne” albo nowego archiwum. Nowy podfolder ma sens, gdy zbiera rozpoznawalny temat; nie twórz pustej hierarchii na zapas. Unikaj zbędnych poziomów, zwłaszcza gdy folder zawiera tylko jeden podfolder: jeśli nie pełni on istotnej funkcji, umieść jego zawartość poziom wyżej, z uwzględnieniem istniejących ścieżek i uzgodnionego zakresu zmian. Nazwy i daty dobieraj do konwencji folderu i rzeczywistej daty sprawy.
5. Kierunek OneDrive/Offline wynika z przeznaczenia i decyzji użytkownika. Nie zakładaj, że każda rzecz używana przez agenta należy do Offline ani że migracja jednego folderu zezwala przenosić inne projekty.

## Zachowanie wartości zamiast artefaktów

- Porównaj stare plany, eksporty i kopie skilli z aktualnym właścicielem wiedzy: kodem projektu, aktywnym skillem lub istniejącymi notatkami. Nie odtwarzaj dawnego mechanizmu tylko dlatego, że znaleziono jego plan.
- Brakujące wartościowe pomysły syntetyzuj w istniejącym tematycznym `notes.md`. Pomiary i decyzje oznacz datą oraz zakresem; odróżnij obserwację, propozycję, akceptację i wdrożenie. Nie zapisuj pełnych transkrypcji, starych identyfikatorów ani powtarzalnych instrukcji bez potrzeby.
- Do `archiwum.md` przenoś nieaktualną treść tylko wtedy, gdy ma nadal uzasadnioną wartość i taki podział został uzgodniony. Nie twórz automatycznie archiwum wszystkiego.
- Ze skryptu można zachować sam wzór, parametry i kryteria kontroli. Kod zachowuj, gdy daje konkretną korzyść przy ponownym użyciu. Usuń zależność od dawnego stagingu, jeśli poprawienie skryptu należy do zleconej migracji.
- Jeśli wybrano tylko produkt finalny, zachowaj go oraz jawnie uzgodniony wzór; nie zostawiaj domyślnie wszystkich prób, źródeł i preview. Dokument źródłowy i produkt finalny mogą mieć niezależną wartość — wybór wynika z treści i decyzji użytkownika.
- Przed usunięciem nośnika zapisz syntezę, odczytaj ją i sprawdź zachowanie znaczenia. Zapis pomysłów nie oznacza aktualizacji aktywnego skilla, usługi lub konfiguracji.

## Publikacje dydaktyczne

- Publikacje i ich pliki centralizuj w Zotero zgodnie z uzgodnionym zakresem. Przy przedmiocie lub temacie pozostaw krótki plik Markdown z tytułem, autorem, rokiem i odnośnikiem `zotero://select/...` do właściwego rekordu. Własne scenariusze i zadania pozostają w folderach zajęć.
- Przed usunięciem lokalnej kopii sprawdź tożsamość publikacji, poprawność rekordu, rzeczywistą dostępność właściwego załącznika i zgodność jego treści; napraw nieaktualne ścieżki. Fragmenty lub odrębne wydania zachowuj zgodnie z ich wartością, nie zakładaj tożsamości na podstawie tytułu. Pracuj paczkami w zakresie uzgodnionym z użytkownikiem.
## Migracja i duplikaty

- Ustal konkretne źródła i cele. Przy kolizji nie nadpisuj pliku; porównaj wersje. Nazwy typu „podpisana”, „projekt” i „final” są wskazówkami, nie dowodami statusu dokumentu.
- Przed dużym transferem sprawdź dostępne miejsce, lokalność pliku i koszt odczytu lub pobrania. Dla zwykłego przeniesienia najpierw zapisz kopię w celu i porównaj SHA256. Dopiero po zgodności i w granicach zlecenia usuń źródło. Przy zmianie treści lub nazwy sprawdź odpowiednio treść, strukturę i działanie referencji; hash zmodyfikowanego pliku naturalnie będzie inny.
- Identyczne hashe dowodzą zgodności bajtowej. Różne hashe nie dowodzą różnej wartości. Przy porównaniu PDF uwzględnij wszystkie strony, podpisy cyfrowe, adnotacje, załączniki i inne istotne elementy. Identyczne renderowanie i tekst nie wystarczają, jeśli pozostają niesprawdzone elementy mogące odróżniać wersje. Przy niepewności zachowaj obie, nazwij różnicę i poproś o decyzję przed skasowaniem.
- Oryginalny PDF w Pobranych nie jest jeszcze uporządkowanym dokumentem docelowym. Rozdziel usunięcie odtwarzalnych podglądów od migracji źródła; nie rozszerzaj zgody na usuwanie PNG na kasowanie PDF.
- Po migracji odczytaj cel, sprawdź usunięte źródła i pozostałą zawartość. Gdy wcześniej wracały pliki z OneDrive, zrób późniejszą kontrolę wskazanych ścieżek. Nie obiecuj trwałego rozwiązania synchronizacji na podstawie jednego sprawdzenia; nie zmieniaj konfiguracji OneDrive bez zlecenia.

## Ścieżki i techniczne pozostałości Windows

- Przed rekursywnym usunięciem lub ruchem potwierdź pełny rozwiązany cel. Używaj operacji PowerShell z LiteralPath. Rozpoznaj rzeczywiste dowiązania i junctions, zanim wejdziesz do ich celów. Atrybut ReparsePoint w OneDrive sam nie dowodzi dowiązania — może oznaczać plik chmurowy; sprawdź LinkType/Target i w razie potrzeby typ punktu ponownej analizy. Nie traktuj niepobranego pliku jako pustego lub brakującego.
- Puste `.git`, `.agents` i katalogi tymczasowe można usunąć w zatwierdzonym zakresie po sprawdzeniu również ukrytej zawartości. Nie kasuj rzeczywistej historii Git, instrukcji ani dirty worktree jako „pozostałości”.
- Dla node_modules sprawdź pakiet projektu, lockfile, metadane menedżera i typ katalogu. Zestaw narzędzi dostarczony przez runtime może być odtwarzalny; nazwa node_modules sama nie jest zgodą na usunięcie ani dowodem jego pochodzenia. Nie uruchamiaj instalatora lub usługi, aby tylko uporządkować pliki.
- Przy przenoszeniu projektu sprawdź `.code-workspace`, skróty, konfiguracje i skrypty odnoszące się do starego katalogu. Relatywne ścieżki przelicz względem nowego miejsca; stabilne cele poza projektem mogą mieć ścieżki absolutne. W walidacji rozróżnij ścieżki absolutne od relatywnych — nie doklejaj absolutnego celu do katalogu projektu. Zachowaj istniejące settings i potwierdź, że referencje wskazują właściwe istniejące foldery.
- Poprawienie workspace nie zmienia automatycznie zapisanego katalogu zadania w Codexie, terminalu czy edytorze. Po migracji używaj jawnie nowego workdir. Jeśli pusty stary katalog blokuje proces, nazwij to pozostałością do usunięcia po zwolnieniu blokady; nie zamykaj cudzych procesów ani nie twórz obejścia udającego zakończony ruch.

## Zmiany tego skilla

Przed zmianą ustal jego wersjonowane źródło, stan pracy i obowiązujący proces repozytorium. Zmieniaj jednego właściciela instrukcji, a prywatne lokalizacje i dane zachowuj poza publicznym repozytorium. Sprawdź powiązane odnośniki, zakres, walidację formatu i zachowanie na odpowiednich przykładach; oddziel zmianę źródła od opublikowania oraz aktywacji.

## Wynik dla użytkownika

Podaj krótko: co zachowano i gdzie, co zsyntetyzowano, co usunięto, jak zweryfikowano i co jeszcze pozostało. Linkuj istotne miejsca. Nie twórz dodatkowego manifestu, logu migracji, backupu ani raportu jako pliku, jeśli nie ma dla niego konkretnej potrzeby. Na pytanie o następny krok ponownie sprawdź źródło.
