# Próba v17 dla pojedynczego repozytorium

Kandydat do przeglądu w #1035. Samo zbudowanie programu nie zezwala na aktywację.
[Warunki aktywacji i powrotu](DIRECT-PL.md) dotyczą wspólnej bazy i jedynego procesu zapisującego.

## Różnice względem v10 zaobserwowane w v15

W symulacji 35 scenariuszy v15 zgadza się z v14 we wszystkich, a z v10 w 25.
Dla pozostałych przypadków wydłużono obserwację, ponownie uruchamiając proces
i przesuwając zegar testowy. Liczby zapisów dotyczą całego scenariusza v15.

| Przypadek | Obserwacja i wynik |
| --- | --- |
| lost | Brak odpowiedzi po zapisie. Po odczycie potwierdzono status. Jeden zapis, inny stan pośredni bazy. |
| partial-write | Urwana odpowiedź po zapisie. Potwierdzono status bez powtórki. Różnica w bazie. |
| archive-lost | Po potwierdzeniu przywrócenia karty z archiwum kolejna tura ustawiła status. Dwa różne zapisy. |
| pr-applied | Odczyt potwierdził wpis FLOW, następna tura ustawiła status. Dwa różne zapisy. |
| stale | Po nieaktualnym odczycie proces czekał na zgodne dane. Jeden zapis. |
| hidden | Symulator ponownie ujawnił status. Potwierdzenie po kolejnym odczycie. Jeden zapis. |
| partial | Niepełna lista komentarzy wstrzymała operację. Po podaniu pełnej listy jeden zapis. |
| count-mismatch | Rozbieżne liczby komentarzy wstrzymały operację. Po uzgodnieniu danych jeden zapis. |
| not-applied | Brak dowodu ustawienia statusu. Jedna próba zamiast dwóch, zero skutków, wymagana kontrola operatora. |
| pr-lost | Brak dowodu wpisu FLOW. Jedna próba zamiast dwóch, zero skutków, wymagana kontrola operatora. |

W dwóch ostatnich przypadkach po trzech kontrolach odczytowych wpis pozostał
zarezerwowany. Dwa kolejne restarty nie wznowiły wysyłki. Kolejne zgłoszenie
zostało wybrane. Brak dowodu może bezterminowo uniemożliwić pełny powrót
do oryginalnego v10. Od v16 można odizolować operację przez `quarantine-native` i wrócić do reguł v10 na zaktualizowanym kontrolerze. Kwarantanna nie potwierdza skutku i nie uprawnia do ponowienia zapisu.
Przy pierwszym takim wpisie wstrzymaj rozszerzanie pilota, zabezpiecz stan
i użyj procedury inspekcji. Nie usuwaj rezerwacji ręcznie.

## Sprawdzenie wydania

W jednorazowym środowisku Linux z prywatną siecią (tylko lo), bez sekretów,
jako użytkownik bez uprawnień administratora, z prywatnym katalogiem tymczasowym,
uruchom z katalogu repozytorium po kompilacji release bez funkcji laboratoryjnych

```sh
python3 -IB decision/release_check.py decision/target/release/agf-decision-v1
```

Test na syntetycznej bazie sprawdza odrzucenie niepoprawnego poświadczenia,
wykluczenie dwóch selektorów, uruchomienie procesu, wybór zadania i odmowę
obniżenia wersji bazy z oczekującym zadaniem. Nie wykonuje połączeń z GitHub.

## Warunki pilota v17

Przed zatrzymaniem obecnej usługi zweryfikuj środowisko poleceniem
`readiness-native` według [instrukcji operatora](DIRECT-PL.md).
Wybierz jawnie profil `standard` tylko dla zatwierdzonego wdrożenia
z prywatnym plikiem lokalnym. Domyślny profil `strict` wymaga źródła w RAM.
Profil standardowy zachowuje ryzyko odczytu danych z dysku, kopii i swapu.
Odmowa pobrania poświadczenia zatrzyma start całego kontrolera.

Sprawdź uprawnienia instalacji do issues i pull requests, odczyt tablicy,
jej pola Status i viewerCanUpdate. Wymagane są review, wspólny smoke,
sprawdzona kopia i decyzja o przełączeniu. Po uruchomieniu potwierdź jednego
właściciela kolejki oraz dotychczasową obsługę pozostałych repozytoriów.
