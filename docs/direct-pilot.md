# Pilot kilku repozytoriów

Pole rust_direct_repository_id nadal wskazuje główny projekt. Opcjonalne rust_direct_additional_repository_ids przyjmuje listę jednego lub dwóch dodatkowych identyfikatorów aktywnych projektów. Nie powtarzaj identyfikatorów. Bez głównego projektu nie wolno podawać listy. Profil poświadczeń i uprawnienia pozostają bez zmian.

Kontroler uruchamia jeden proces dla każdego wybranego projektu. Każdy dostaje dane i poświadczenia własnego projektu. Lista identyfikatorów służy wyłącznie do sprawdzenia właścicieli operacji i uwzględnienia limitów we wspólnej kolejce SQLite. Kontroler wykonuje jedno zadanie na raz. Wybór zadania dla innego procesu wymaga ponownego wyboru przez właściwy proces. Jeśli zmieniła się kolejność i proces nie jest właścicielem nowej pozycji, kontroler wraca do kolejki bez wysyłania.

## Weryfikacja przed aktywacją

Na Linuksie uruchom w katalogu decision polecenia cargo test --locked --release oraz cargo build --locked --release. W katalogu głównym repozytorium wykonaj

```sh
AGF_TEST_MULTI_BINARY="$PWD/decision/target/release/agf-decision-v1" python3 -B -m unittest discover -s tests -p test_direct_fleet.py -v
```

Trzy testy muszą przejść bez pominięć. Tryb z listą wymaga binarki /opt/agent-github-flow-mvp/worker-v18/agf-decision-v1 i odpowiedzi startowej wersji 18. Dotychczasowy tryb pojedynczy zachowuje worker-v16. Sprawdź pełny SHA kontrolera, sumę binarki, readiness-native i uprawnienia plików. Zatrzymaj usługę dopiero po opróżnieniu kolejki. Potwierdź brak nierozliczonych operacji i kwarantanny przenoszonych projektów, zachowaj poprzednią konfigurację i sprawdź odtwarzalność kopii. Po starcie porównaj liczbę procesów z listą projektów i sprawdź obsługę rzeczywistych zadań osobno.

## Powrót do pojedynczego projektu

Po zatrzymaniu i potwierdzeniu opróżnienia kolejki usuń tylko dodatkową listę, zachowując profil i aktualną bazę. Nie usuwaj operacji ani historii. Jeśli dodatkowy projekt ma nierozliczoną operację albo kwarantannę, najpierw obsłuż ją w dotychczasowym trybie. Proces odrzuca obcego właściciela.
