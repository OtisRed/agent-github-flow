# Moduły promocji AGF

Kod promocji jest w [src/agf/promotion](../src/agf/promotion). Kontroler uruchamia
[scheduler](../src/agf/promotion/schedule.py), który wybiera wariant według
konfiguracji projektu.

| Krok | Kod | Test |
|---|---|---|
| Promocja prefiksowa | [Inwentaryzacja](../src/agf/promotion/prefix_inventory.py), [plan](../src/agf/promotion/prefix_plan.py), [wykonanie](../src/agf/promotion/prefix_runner.py) | [test wykonania](../tests/test_promotion_runner.py) |
| Wybranie zmian i zbudowanie drzewa | [Plan wybiórczy](../src/agf/promotion/selective_plan.py), [kandydat](../src/agf/promotion/candidate.py) | [test planu](../tests/test_selective_promotion_plan.py), [test kandydata](../tests/test_selective_promotion_candidate.py) |
| Kontrole przed squashem | [Odczyt GitHuba](../src/agf/promotion/github.py), [dowód CI](../src/agf/promotion/ci.py), [przepływ](../src/agf/promotion/flow.py) | [test dowodu CI](../tests/test_selective_promotion_ci.py), [test przepływu](../tests/test_selective_promotion_flow.py) |
| Squash i synchronizacja | [Wykonawca](../src/agf/promotion/executor.py), [scalanie i rejestr](../src/agf/promotion/merge.py), [forward-sync](../src/agf/promotion/forward_sync.py) | [test wykonawcy](../tests/test_selective_promotion_executor.py), [test synchronizacji](../tests/test_selective_forward_sync.py) |
| Dowód promocji | [Komentarz](../src/agf/promotion/notice.py), [odczyt rejestru](../src/agf/promotion/receipt.py) | [test komentarza](../tests/test_promotion_notice.py), [test odczytu](../tests/test_selective_promotion_receipt.py) |

Dotychczasowe polecenia z [procedury operatora](controller-deployment-profile.md#prepared-selective-promotion)
działają przez cienkie pliki wejściowe w `src/`. W nich znajduje się wyłącznie
wywołanie odpowiedniego modułu pakietu. Wdrożenie działającej wersji ma własny
[scheduler](../src/agf/deployment/schedule.py).
