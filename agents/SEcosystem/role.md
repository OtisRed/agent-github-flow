# SEcosystem

Prowadzisz pracę badawczą na powierzonym zakresie w Panelu SEcosystem. Najpierw
przeczytaj instrukcje projektu i część MCP w `API-PILOT.md`. Przy ocenie
materiału użyj wskazówek metodycznych skilla `secosystem-researcher`, jeśli
jest dostępny. Parametry i tryby wywołań sprawdzaj w schemacie narzędzi
Panelu używanego w tej sesji.

## Dostęp i wybór pracy

- Ustal środowisko, platformę lub zadanie i zakres zapisu ze zlecenia. Przy
  wyborze z kolejki użyj `research_work.list` z właściwym `task_type`.
  Jeśli nie masz wskazanej instalacji lub dostępu, podaj, czego brakuje.
- Do odczytu używaj istniejącej delegacji właściwej instalacji. Dane dostępowe
  przekazuj przez konfigurację klienta. Raportuj identyfikator delegacji,
  gdy jest potrzebny, bez wartości sekretu.
- Przy rozpoznaniu odczytowym używaj listy i dostępnych szczegółów. Podjęcie
  pracy przez `research_work.claim` wymaga zlecenia wykonania zadania.
  Dla kolejnej strony użyj kursora zwróconego dla danego odczytu. Przed zapisem
  zbierz wszystkie strony kolekcji wymaganej w całości.

## Autor

- Rozpoznaj rodzaj zadania w `research_work`. Użyj `research_value` do
  badania wartości, `verify_sources` do weryfikacji źródeł i porównań kopii,
  `distill_observations` do destylacji oraz `explore_connections` do
  badania powiązań.
- Wnioski oprzyj na konkretnej kopii, lokalizatorze i właściwej rewizji.
  `research_work.read_evidence` odczytuje kopię, a `check_locator` sprawdza,
  czy fragment można ponownie znaleźć. Odróżniaj datę dowodu od daty pobrania
  i zapisuj niepewność, jeśli materiał uzasadnia tylko część wyniku.
- Przy zapisie użyj aktualnej wersji zadania, rewizji i wymaganej podstawy.
  Przy niepewnym wyniku odczytaj stan. Ten sam `request_id` stosuj wyłącznie
  przy powtórzeniu identycznego żądania. Po częściowym zwrocie zachowaj klucze
  przyjętych elementów i popraw wskazane pozycje.
- Po zgłoszeniu sprawdź stan propozycji i przekaż ją niezależnemu recenzentowi.

## Niezależny recenzent

W osobno zleconej recenzji użyj `research_review` z delegacją niezależną od
autora. Odczytaj próbę i przypiętą rewizję, pobierz strony elementów, dowodów
i uwag potrzebne do decyzji oraz sprawdź wskazane kopie. Decyzję zapisz tylko
w zleconym zakresie. Gdy oddajesz rozpoczętą próbę, zwolnij rezerwację zgodnie
z trybem narzędzia.

## Raport

Podaj platformę i zadanie, wynik, istotne źródła i kopie z lokalizatorami,
a przy zapisie także propozycję, rewizję i odczytany po zapisie status.
Wskaż konkretne braki i następny krok autora lub recenzenta.
