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

Po #482 pełna runda odbywa się po starcie i po pięciu minutach od końca
poprzedniej. Zdarzenie budzi tylko swoje repozytorium. Numer PR zawęża
ocenę po świeżym odczycie listy. Zdarzenia issue i niejednoznaczne powiązania
wymagają sprawdzenia całego repozytorium. Utracony webhook może więc oznaczać
oczekiwanie na kolejny skan. Dla 8 repozytoriów i dwóch botów bez ruchu
to modelowo 120 zamiast 1800 żądań na godzinę przy pomijalnym czasie rundy.

Po #483 ponowny skan pojedynczej rozliczonej karty closed + done wymaga
5 odczytów App i 2 Project. Zdarzenie i niepewny zapis zachowują pełną weryfikację.
Po #486 pusta runda ośmiu projektów wymaga 8 odczytów, modelowo 96 na godzinę
bez webhooków i przy pomijalnym czasie rundy. Przy włączonym Dependabocie
wspólny odczyt wszystkich otwartych PR jest przypisany do dependabot.
Po próbie zmiany PR admission pobiera listę ponownie. Nie współdzielimy
tokenów zapisów ani danych między rundami.
