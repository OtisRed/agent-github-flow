# Mapa kodu i testów AGF

Kontroler na Mikrusie startuje z [src/mvp_service.py](../src/mvp_service.py).
Implementację prowadzą pakiety pod [src/agf](../src/agf/). Pliki uruchamiane
przez systemd i polecenia operatora są w katalogu src, a jednostki w [deploy](../deploy/).

| Obszar | Punkt wejścia lub decyzja | Testy |
| --- | --- | --- |
| Kontroler i kolejka | [start i cykl pracy](../src/agf/controller/service.py), [HTTP](../src/agf/controller/http.py), [odbiór webhooka](../src/agf/controller/intake.py), [harmonogram uzgadniania](../src/agf/controller/reconciliation.py), [SQLite](../src/agf/controller/store.py) | [restart](../tests/test_mvp_service.py), [kolejka po restarcie](../tests/test_mvp_scan_progress.py), [harmonogram](../tests/test_mvp_controller_schedule.py) |
| GitHub i tablica | [transport](../src/agf/github/transport.py), [odczyt Projectu](../src/agf/github/projects.py), [adapter zapisu](../src/mvp_github.py), [decyzja i worker karty](../src/agf/issues/) | [GitHub i Project](../tests/test_mvp_github.py), [decyzje](../tests/test_mvp_decision.py), [worker](../tests/test_mvp_worker.py) |
| Admission i Dependabot | [reguły admission](../src/agf/admission/policy.py), [obsługa kontroli](../src/agf/admission/service.py), [intake Dependabota](../src/agf/dependabot/intake.py) | [wiele workflow](../tests/test_pr_admission_multiflow.py), [wznowienia](../tests/test_pr_admission_runner.py), [intake](../tests/test_dependabot_intake.py) |
| Promocja | [mapa promocji](promotion-modules.md), [wykonanie i ponowienia](../src/agf/promotion/executor.py), [synchronizacja](../src/agf/promotion/forward_sync.py) | [weryfikacja CI](../tests/test_selective_promotion_ci.py), [wykonawca](../tests/test_selective_promotion_executor.py), [synchronizacja](../tests/test_selective_forward_sync.py) |
| Wdrożenie i rollback | [harmonogram](../src/agf/deployment/schedule.py), [rejestr](../src/agf/deployment/state.py), [ponowienie operatorskie](../src/deployment_operator_retry.py), [wykonawca kontrolera](../src/agf/deployment/controller_executor.py), [wykonawca projektów](../src/agf/deployment/project_executor.py) | [pełna ścieżka](../tests/test_deployment_full_flow.py), [paczka i rollback](../tests/test_agf_controller_executor.py), [protokół wykonawcy](../tests/test_ondemand_executor.py) |
| Archiwizacja | [krok nocny](../src/agf/archive/nightly.py), [reguły kart](../src/agf/archive/policy.py), [dowód promocji](../src/agf/archive/promotion_evidence.py), [dowód sprzątania](../src/agf/archive/cleanup_evidence.py), [raport](../src/agf/archive/report.py) | [reguły](../tests/test_mvp_archive.py), [promocja](../tests/test_archive_promotion.py), [sprzątanie](../tests/test_archive_cleanup.py), [raport](../tests/test_cleanup_report.py) |
| Operacje i narzędzia | [alerty](../src/runtime_alerts.py), [limity API](../src/mvp_rate_limits.py), [liczniki żądań](../src/request_counts.py), [ewidencja worktree](../skills/github-flow/scripts/task.py) | [alerty](../tests/test_runtime_alerts.py), [limity](../tests/test_mvp_rate_limits.py), [liczniki](../tests/test_request_counts.py), [worktree](../tests/test_task_workspace.py) |

W archiwizacji [archive_cards.py](../src/archive_cards.py) uruchamia odczyt
kandydatów i opcjonalną archiwizację, [archive_promotion.py](../src/archive_promotion.py)
odczytuje dowód dla wskazanego zadania, a [cleanup_report.py](../src/cleanup_report.py)
jest wejściem [timera raportu](../deploy/agf-cleanup-report.timer).
Warunki nocnej i ręcznej archiwizacji są w tym samym pakiecie.

## Co uruchamia CI

| Zestaw | Jak trafia do CI |
| --- | --- |
| Testy Node kodu w src i skilla | Workflow uruchamia `node --test src/*.test.mjs` oraz `node --test skills/github-flow/tests/*.test.mjs`. |
| Testy Pythona i monitor kopii | Workflow wykrywa `tests/test_*.py` i wykonuje [test PowerShell](../tests/test_backup_monitor.ps1). Testy wymagające roota mają osobny warunek pominięcia. |
| Próba odbiornika webhooków | CI osobno wykrywa `test_*.py` w [spikes/mikrus-webhook](../spikes/mikrus-webhook/). |
| Odłączony odbiór i odtwarzanie kolejki | [Test odbioru](../tests/test_webhook_ingress.py) i [test rejestru](../tests/test_worker_ledger.py) wywołują odpowiednio [scenariusz odbioru](../tests/ingress-resolver-integration.mjs) i [scenariusz odtwarzania](../tests/recovery-cycle-integration.mjs). CI przekazuje przypiętą rewizję jako `AGF_CONTROLLER_ROOT` i interpreter jako `AGF_NODE`. |
| Próby uruchomieniowe | [Próba systemd](../scripts/rehearse-agf-deployment.py) i [próba Chef-test](../spikes/chef-test/README.md) są operatorskie. CI wykonuje [test funkcji próby systemd](../tests/test_agf_deployment_rehearsal.py). |

Rejestr `worker_ledger.py` jest elementem odłączonej próby CI, która sprawdza odzyskiwanie po przerwanej operacji w przypiętej wersji cyklu. Produkcyjny kontroler używa rejestru `agf.controller.store`. Zachowujemy próbę dopóki jej zachowanie przy restarcie i odtworzeniu nie jest równoważnie zweryfikowane dla utrzymywanej ścieżki. Zob. [kontrakt roboczy](worker-import-draft.md).

Wykaz komend utrzymują [Repository CI](../.github/workflows/ci.yml) i
[zaufane CI promocji](../.github/workflows/promotion-trusted.yml).
Wynik CI potwierdza testy konkretnego commita. Uruchomione wydanie oraz
powrót w rzeczywistym środowisku wymagają [osobnego dowodu](controller-deployment-profile.md).
