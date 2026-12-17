# Koszt API kontrolera

Porównuj te same scenariusze i długości okien. Na bazie 0f3b5e6 syntetyczna pusta runda
8 projektów z admission, w tym 2 z Dependabotem, kosztowała 10 odczytów App.
Jedna aktywna karta zamkniętego issue już w done, bez niepewnego zapisu, po jednej
stronie wyników, kosztowała 10 odczytów App i 4 Project. Użyto process_one z
FakeTransport z test_mvp_github oraz run_admission z pustymi listami PR.

W dzienniku usługi sumuj attempts według work, repo, credential, resource i result.
deferred oznacza żądania zatrzymane lokalnie. Worker raportuje przy statystykach
kolejki, w przybliżeniu co minutę. Liczone są zakończone próby wspólnego transportu
mvp_github.request, także błędy sieciowe. Nie jest to licznik rozliczeniowy GitHuba.
Poza pomiarem pozostają osobne klienty HTTP, git, gh oraz ostatnie nieopublikowane
okno po przerwaniu procesu. Brak identyfikacji trafia do other lub repo=0.
