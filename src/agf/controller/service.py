"""Run one controller process on a private POSIX host; no implicit bootstrap."""
import argparse
from request_counts import report, worker_step
import fcntl
import json
import os
import queue
import signal
import sqlite3
import stat
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mvp_credentials import AppToken, load_app_private_key, read_private_file
from agf.archive.promotion_evidence import archive_evidence, historical_merges
from agf.archive.nightly import NightlyArchive
from agf.issues.decision import _date
from mvp_rate_limits import Credential, rate_limits
from mvp_errors import report_read_failure
from mvp_github import GitHub
from agf.controller.http import make_server
from agf.controller.reconciliation import (
    Rotation, ScanBacklog, collect_in_background, drain_scan_results, initial_night,
    plan_maintenance, plan_work, queue_report, stage_one,
)
from agf.controller.store import Store, sqlite_busy
from agf.controller.postgres import PostgresQueueError
from agf.controller.postgres_release import PostgresRelease, ReleaseQueue
from agf.issues.worker import process_one
from agf.issues.rust_decision import selection
from agf.issues import direct, native, project_gate, protected
from agf.promotion.prefix_plan import SHA
from agf.promotion.schedule import promotion_mode, run_promotions
from agf.promotion.executor import forward_sync_retry_due, notice_retry_due, run_prepared_promotion
from agf.promotion.merge import SelectiveMergeJournal
from agf.deployment.schedule import run_deployments
from agf.deployment.source import deployment_checks, deployment_targets
from agf.deployment.state import DeploymentState
from agf.admission.service import AdmissionWake, build_readers, run_admission
from agf.admission.github import normalize_retry_targets
from webhook_ingress import validate_registry


def _private_directory(path):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("State directory must be private and service-owned")


def _pause_busy_queue(error, stop):
    if not _is_queue_busy(error):
        raise error
    print("FLOW attention: issue-queue-busy", file=sys.stderr, flush=True)
    stop.wait(1)


def _is_queue_busy(error):
    return isinstance(error, direct.QueueBusy) or sqlite_busy(error)


def _lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Invalid controller lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def validate_config(config, *, postgres_test=False):
    if not isinstance(config, dict):
        raise ValueError("Invalid config")
    if 'archive_enabled' in config and type(config['archive_enabled']) is not bool:
        raise ValueError("Invalid archive setting")
    if 'deployment_state_path' in config and (not isinstance(config['deployment_state_path'], str) or not os.path.isabs(config['deployment_state_path'])):
        raise ValueError("Invalid deployment state path")
    for name in ("app_id", "installation_id", "port"):
        if type(config.get(name)) is not int or config[name] <= 0:
            raise ValueError("Invalid config")
    if config["port"] > 65535:
        raise ValueError("Invalid port")
    for name in ("state_path", "webhook_secret_path", "project_token_path", "app_key_path"):
        if not isinstance(config.get(name), str) or not os.path.isabs(config[name]):
            raise ValueError("Invalid config path")
    if 'deployment_state_path' in config and os.path.realpath(config['deployment_state_path']) == os.path.realpath(config['state_path']):
        raise ValueError("Controller and deployment require separate databases")
    projects = config.get("projects")
    if not isinstance(projects, list) or not projects:
        raise ValueError("No configured projects")
    ids = []
    for project in projects:
        if not isinstance(project, dict) or type(project.get("repository_id")) is not int or project["repository_id"] <= 0:
            raise ValueError("Invalid project")
        mode = _validate_promotion_and_archive(project)
        _validate_deployment(config, project, mode)
        if 'status_enabled' in project and type(project['status_enabled']) is not bool:
            raise ValueError("Invalid status setting")
        if 'admission_enabled' in project and type(project['admission_enabled']) is not bool:
            raise ValueError("Invalid admission setting")
        if 'dependabot_enabled' in project and type(project['dependabot_enabled']) is not bool:
            raise ValueError("Invalid Dependabot setting")
        if project.get('dependabot_enabled') is True and (project.get('status_enabled') is False
                or project.get('admission_enabled') is not True):
            raise ValueError("Dependabot requires the central status and admission owners")
        if 'pr_flow_enabled' in project and type(project['pr_flow_enabled']) is not bool:
            raise ValueError("Invalid PR handoff setting")
        _validate_admission(project)
        ids.append(project["repository_id"])
        authors = project.get("trusted_author_ids")
        if (not isinstance(authors, list) or not authors or any(type(value) is not int or value <= 0 for value in authors)
                or len(set(authors)) != len(authors)):
            raise ValueError("Invalid trusted authors")
        _date(project.get("enrolled_at"))
        if project.get("pr_flow_enabled") is True:
            if (project.get("status_enabled") is False
                    or type(project.get("pr_flow_app_author_id")) is not int
                    or project["pr_flow_app_author_id"] not in authors
                    or _date(project.get("pr_flow_enrolled_at")) < _date(project["enrolled_at"])):
                raise ValueError("Invalid PR handoff configuration")
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate project")
    direct.selection(config, native.selection(config, selection(config)) or selection(config), postgres_test=postgres_test)
    return config


def _validate_promotion_and_archive(project):
    mode = promotion_mode(project)
    if "promotion_notice_since" in project:
        _date(project["promotion_notice_since"])
        bot = project.get("admission_sync_bot_id")
        if type(bot) is not int or bot <= 0:
            raise ValueError("Promotion notice requires an App bot identity")
    if "archive_require_evidence" in project and type(project["archive_require_evidence"]) is not bool:
        raise ValueError("Invalid archive evidence setting")
    historical_merges(project)
    if "archive_legacy_prefix_tip" in project:
        tip = project["archive_legacy_prefix_tip"]
        if not isinstance(tip, str) or not SHA.fullmatch(tip):
            raise ValueError("Invalid historical prefix tip")
    path = project.get('selective_request_path')
    if 'selective_request_path' in project and (not isinstance(path, str) or not os.path.isabs(path)):
        raise ValueError("Invalid selective promotion request path")
    sync = project.get('selective_sync_enabled', False)
    if type(sync) is not bool or (sync and (not path or type(project.get('admission_sync_bot_id')) is not int
                                           or project['admission_sync_bot_id'] <= 0)):
        raise ValueError("Invalid selective forward-sync configuration")
    return mode


def _validate_deployment(config, project, mode):
    source = project.get('deployment_promotion_source', 'prefix')
    if 'deployment_historical_pin' in project:
        from agf.deployment.historical import validate_historical_pin
        validate_historical_pin(project['deployment_historical_pin'])
        if source != 'prefix' or project.get('deployment_enabled') is not True or project.get('deployment_guarded') is not True:
            raise ValueError('Historical pin requires guarded prefix deployment')
    if source not in ('prefix', 'selective'):
        raise ValueError("Invalid deployment promotion source")
    if mode == 'selective' and project.get('deployment_guarded') is True and source != 'selective':
        raise ValueError("Selective promotion requires selective deployment evidence")
    if 'deployment_guarded' in project and type(project['deployment_guarded']) is not bool:
        raise ValueError("Invalid deployment guard setting")
    if project.get('deployment_guarded') is True and ('deployment_state_path' not in config or project.get('promotion_enabled') is not True):
        raise ValueError("Deployment guard requires promotion and deployment state")
    if project.get('deployment_guarded') is True and project.get('deployment_enabled') is not True:
        raise ValueError("Deployment guard requires the live version checker")
    if 'deployment_enabled' in project and type(project['deployment_enabled']) is not bool:
        raise ValueError("Invalid deployment setting")
    smoke_only = project.get('deployment_smoke_only', False)
    auto_retry = project.get('deployment_auto_retry_unstarted', False)
    if type(auto_retry) is not bool or (auto_retry and smoke_only is not True):
        raise ValueError("Automatic retry requires a smoke-only deployment")
    if 'deployment_operator_retry_guard' in project:
        guard = project['deployment_operator_retry_guard']
        if (not isinstance(guard, str) or not os.path.isabs(guard) or smoke_only
                or project.get('deployment_enabled') is not True):
            raise ValueError('Operator retry requires a fixed guard and a production deployment')
    main_only = project.get('deployment_main_only', False)
    if type(main_only) is not bool or (main_only and (
            smoke_only or project.get('deployment_enabled') is not True)):
        raise ValueError("Main-only deployment requires a production executor")
    if source == 'selective' and (mode == 'prefix' or smoke_only or project.get('deployment_enabled') is not True):
        raise ValueError("Selective deployment evidence requires a selective or paused production deployment")
    if type(smoke_only) is not bool or (smoke_only and (
            project.get('deployment_enabled') is not True or 'deployment_state_path' not in config
            or project.get('deployment_guarded') is True)):
        raise ValueError("Smoke-only deployment requires a ledger and cannot guard production promotion")
    if project.get('deployment_enabled') is True:
        checks = project.get('deployment_checks')
        targets = set(deployment_targets(project))
        if ((not smoke_only and project.get('deployment_guarded') is not True)
                or not isinstance(project.get('deployment_executor'), str)
                or not os.path.isabs(project['deployment_executor'])
                or (isinstance(checks, dict) and set(checks) != targets)):
            raise ValueError("Invalid deployment configuration")
        for target in targets:
            deployment_checks(project, target)


def _validate_admission(project):
    if project.get('admission_enabled') is True:
        bot = project.get('admission_sync_bot_id')
        if bot is not None and (type(bot) is not int or bot <= 0):
            raise ValueError("Invalid admission sync bot")
        if project.get('admission_workflow_event', 'pull_request') not in ('pull_request', 'pull_request_target'):
            raise ValueError("Invalid admission workflow event")
        checks = project.get('admission_tests')
        if (not isinstance(checks, list) or not checks
                or any(not isinstance(c, dict) or not isinstance(c.get('context'), str) or not c['context']
                       or type(c.get('app_id')) is not int or c['app_id'] <= 0 for c in checks)
                or len({(c['context'], c['app_id']) for c in checks}) != len(checks)):
            raise ValueError("Invalid admission test checks")
        normalize_retry_targets(project.get("admission_retry_targets"),
                                tuple((c["context"], c["app_id"]) for c in checks))


def _load(path, *, postgres_release=False):
    def unique_selection(pairs):
        if any(sum(k == key for k, _ in pairs) > 1 for key in ("rust_decision_repository_id", native.KEY, direct.KEY, direct.EXTRA, protected.PROFILE, "project_token_path", "projects")):
            raise ValueError("Duplicate Rust decision selection")
        return dict(pairs)
    return validate_config(json.loads(read_private_file(path), object_pairs_hook=unique_selection),
                           postgres_test=postgres_release)


def _load_archive(path, *, standalone_report=False):
    config = _load(path)
    if standalone_report and not any(k.startswith("rust_") for k in config):
        # Legacy cleanup reports can run before controller initialization.
        # Never treat an inaccessible or malformed existing DB as absent.
        try:
            os.lstat(config["state_path"])
        except FileNotFoundError:
            config["_protected_archive_store"] = None
            return config
    state = Store(config["state_path"])
    # Never use any marker supplied in user JSON. Bind the actual local store.
    guarded = direct.KEY in config or state.direct_schema()
    protected.check(guarded or protected.PROFILE not in config, "unguarded-fallback")
    config["_protected_archive_store"] = state if guarded else None
    if guarded:
        protected.readiness(config["project_token_path"], protected.profile(config))
    return config


def initialize(config):
    """Explicit first creation only; never restore or replace a missing DB."""
    state = Path(config["state_path"])
    _private_directory(state.parent)
    fd = _lock(str(state) + ".lock")
    try:
        Store(state).initialize()
    finally:
        os.close(fd)


def migrate_v1(config):
    """Upgrade a stopped service's existing state under its regular lock."""
    state = Path(config["state_path"])
    _private_directory(state.parent)
    info = os.stat(state, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("State file must be private and service-owned")
    fd = _lock(str(state) + ".lock")
    try:
        Store(state).migrate_v1()
    finally:
        os.close(fd)


def run(config, *, postgres_controller=None):
    engine = None
    runtime_queue = None
    children = direct.Fleet()
    state = Path(config["state_path"])
    _private_directory(state.parent)
    # Verify owner, file type and permissions without reading its content.
    info = os.stat(state, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("State file must be private and service-owned")
    fd = _lock(str(state) + ".lock")
    server = None
    thread = None
    promotion_thread = None
    deployment_thread = None
    admission_thread = None
    stop = threading.Event()
    wake_admission = AdmissionWake()
    try:
        release = isinstance(postgres_controller, PostgresRelease)
        isolated = postgres_controller is not None and postgres_controller.endpoints is not None
        sqlite_store = Store(state) if release or postgres_controller is None else None
        if not release and sqlite_store is not None and sqlite_store.release_binding() is not None:
            raise ValueError("SQLite state requires its PostgreSQL release profile")
        store = sqlite_store if postgres_controller is None else postgres_controller.store
        guarded = postgres_controller is None and direct.KEY not in config and store.direct_schema() is True
        selected = selection(config)
        owner = native.selection(config, selected)
        direct.selection(config, owner or selected,
                         **({"postgres_test": True} if postgres_controller is not None else {}))
        selected_direct = direct.owners(config)
        if postgres_controller is not None:
            postgres_controller.check(config, selected_direct, alternative_worker=owner or selected)
        if release:
            store = ReleaseQueue(sqlite_store, postgres_controller.store, selected_direct)
            store.check(p["repository_id"] for p in config["projects"] if p.get("status_enabled") is not False)
            sqlite_store.enable_scheduling()
            postgres_controller.store.enable_runtime_queue()
            runtime_queue = postgres_controller.store
        if not isolated:
            engine = native.Worker(owner) if owner else None
            project_token = None
            if selected_direct or guarded:
                project_token = project_gate.memory_token(config["project_token_path"], protected.profile(config))
            elif protected.PROFILE in config:
                raise protected.NotReady("unguarded-fallback")
            if not selected_direct:
                store.next_pending()  # fail closed on a missing or incompatible database
            if owner is not None:
                store.bind_native(owner)
            if not release:
                store.enable_scheduling()
            if project_token is None:
                project_token = Credential(read_private_file(config["project_token_path"]).decode("utf-8").strip(), "project-pat")
            private_key = load_app_private_key(read_private_file(config["app_key_path"]))
        else:
            private_key = None
            from agf.controller.postgres_runtime import PostgresController
            project_token = PostgresController.project_token()
        webhook_secret = read_private_file(config["webhook_secret_path"]).strip()

        def app_token(repository_id, **kwargs):
            if isolated:
                return PostgresController.token()
            return AppToken(config["app_id"], config["installation_id"], repository_id, private_key, **kwargs)

        registry = validate_registry([(config["installation_id"], p["repository_id"]) for p in config["projects"]])
        clients = {}
        scan_clients = {}
        archive_gates = {}
        for project in config["projects"]:
            repository_id = project["repository_id"]
            if project.get("status_enabled") is False:
                continue
            lane = store.lane(repository_id) if release else store
            lane.register_boundary(repository_id, project["enrolled_at"])
            token = app_token(repository_id)
            pr_flow = None
            pr_flow_token = None
            if project.get("pr_flow_enabled") is True:
                pr_flow_token = app_token(repository_id, purpose="pr_handoff")
                pr_flow = {"enrolled_at": project["pr_flow_enrolled_at"],
                           "app_author_id": project["pr_flow_app_author_id"]}
            client = GitHub(repository_id=repository_id, owner=project["owner"], repository=project["repository"],
                            project_owner=project["project_owner"], project_number=project["project_number"],
                            app_token=token, project_token=project_token, pr_flow_token=pr_flow_token)
            clients[repository_id] = (client, project["enrolled_at"], frozenset(project["trusted_author_ids"]), pr_flow)
            endpoint = postgres_controller.endpoints[repository_id] if isolated else None
            if endpoint is not None:
                client.transport = endpoint.transport
            if repository_id in selected_direct:
                integration = {} if postgres_controller is None else {
                    "postgres": postgres_controller.store, "test_binary": postgres_controller.binary,
                }
                if postgres_controller is not None and (reader := postgres_controller.reader_for(repository_id)) is not None:
                    integration.update(project_reader=reader,
                                       project_reader_persistent=postgres_controller.project_reader_persistent)
                if endpoint is not None:
                    integration.update(test_transport=endpoint.transport, test_api_port=endpoint.port)
                children[repository_id] = direct.Direct(state, fd, project, token, pr_flow_token,
                                                        project_token=project_token, repositories=selected_direct,
                                                        **integration)
                if postgres_controller is None:
                    store.live_worker = children
                if endpoint is None:
                    client.transport = project_gate.Pool()
            if project.get("archive_require_evidence") is True:
                archive_gates[repository_id] = archive_evidence(config, project, private_key)
            # A separate read-only client avoids sharing the worker's mutable
            # snapshot and token cache with the background collector.
            scan_token = app_token(repository_id)
            scan_client = GitHub(repository_id=repository_id, owner=project["owner"], repository=project["repository"],
                                 project_owner=project["project_owner"], project_number=project["project_number"],
                                 app_token=scan_token, project_token=project_token)
            if endpoint is not None:
                scan_client.transport = endpoint.transport
            elif repository_id in selected_direct:
                scan_client.transport = project_gate.Pool()
            scan_clients[repository_id] = (scan_client, project["enrolled_at"])
        if set(selected_direct) != set(children):
            raise RuntimeError("Missing direct worker")

        project_gates = {repository_id: worker.gate.client for repository_id, worker in children.items()}

        def next_row():
            if release:
                return store.pick(rotation.selection(), children)
            return children.pick(rotation.selection(), store) if children else store.next_pending(rotation.selection())

        readers = build_readers(config, private_key, store=sqlite_store, clients=clients) if not isolated else {}
        quickfix_queue = queue.SimpleQueue()
        promotion_authors = {p['repository_id']: p['trusted_author_ids'] for p in config['projects']
                             if promotion_mode(p) != 'paused'}

        def quickfix_closed(repository_id, sender_id):
            if sender_id in promotion_authors.get(repository_id, ()):
                quickfix_queue.put(repository_id)

        native_ingress = postgres_controller is not None and not release and postgres_controller.native_ingress
        if native_ingress:
            from agf.controller.native_ingress import NativeIngress
            server = NativeIngress(postgres_controller.binary, store, config["webhook_secret_path"],
                                   config["port"], registry)
        else:
            server = make_server(store, webhook_secret, registry, port=config["port"],
                                 wake_admission=wake_admission if readers else None,
                                 status_repositories=frozenset(clients), quickfix_closed=quickfix_closed,
                                 **({"drain_on_close": True} if postgres_controller is not None else {}))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        if promotion_authors:
            notice_tokens = {
                p["repository_id"]: AppToken(config["app_id"], config["installation_id"], p["repository_id"],
                                            private_key, purpose="promotion_notice")
                for p in config["projects"] if promotion_mode(p) == "selective"
                and p.get("promotion_notice_since") is not None
            }

            sync_journal = None

            def selective_retry_due(project):
                nonlocal sync_journal
                if os.path.lexists(state.with_name('selective-promotions.sqlite')):
                    return False
                if sync_journal is None:
                    sync_journal = SelectiveMergeJournal(state, require_existing=True)
                return (notice_retry_due(project, sync_journal)
                        or (project.get("selective_sync_enabled") is True
                            and forward_sync_retry_due(project, sync_journal)))

            def selective_step(transport, token, project, *, deployment_guard=None, retry_only=False):
                if os.path.lexists(state.with_name('selective-promotions.sqlite')):
                    # Keep the old replay guard authoritative until an operator reconciles it.
                    return 'selective-ledger-migration-required'
                return run_prepared_promotion(transport, token, project, project_token=project_token,
                                              journal_path=state, journal_in_state=True,
                                              notice_token=notice_tokens.get(project["repository_id"]),
                                              deployment_guard=deployment_guard, retry_only=retry_only, wait=stop.wait)

            promotion_thread = threading.Thread(target=run_promotions, args=(stop, config, private_key),
                                                kwargs={"quickfix_queue": quickfix_queue, "selective_step": selective_step,
                                                        "selective_retry_due": selective_retry_due}, daemon=True)
            promotion_thread.start()
        if any(p.get('deployment_enabled') is True for p in config['projects']):
            deployment_thread = threading.Thread(target=run_deployments, args=(stop, config, private_key), daemon=True)
            deployment_thread.start()
        if readers:
            admission_thread = threading.Thread(target=run_admission, args=(stop, wake_admission, readers), daemon=True)
            admission_thread.start()
        zone = ZoneInfo("Europe/Warsaw")
        last_night = initial_night(datetime.now(zone))
        pending_scans = set(scan_clients)  # startup reconciliation
        scan_backlog = ScanBacklog()
        rotation = Rotation()
        next_report = time.monotonic() + 60
        scan_in_progress = bool(pending_scans)
        scan_reason = "startup"
        scan_epoch = 0
        scan_results = None
        scan_results_epoch = None
        nightly_archive = NightlyArchive(
            {repository_id: client[0] for repository_id, client in clients.items()}, archive_gates,
            now=lambda: datetime.now(zone), lock=lambda: _lock(str(state) + ".archive.lock"),
            enqueue=store.enqueue_now if release or postgres_controller is None else store.enqueue, wait=stop.wait,
            store=sqlite_store if sqlite_store is not None and (owner or sqlite_store.guarded() is True) else None,
            direct=children,
        )
        backup_pending = True
        next_scan = time.monotonic()
        while not stop.is_set():
            if not thread.is_alive():
                raise RuntimeError("Webhook listener stopped")
            if promotion_thread is not None and not promotion_thread.is_alive():
                raise RuntimeError("Promotion worker stopped")
            if deployment_thread is not None and not deployment_thread.is_alive():
                raise RuntimeError("Deployment worker stopped")
            if admission_thread is not None and not admission_thread.is_alive():
                raise RuntimeError("Admission worker stopped")
            now = datetime.now(zone)
            monotonic_now = time.monotonic()
            maintenance = plan_maintenance(
                now, monotonic_now, last_night=last_night, next_scan=next_scan,
                pending_scans=bool(pending_scans), backup_pending=backup_pending,
                collecting=scan_results is not None, has_projects=bool(clients))
            if maintenance.nightly:
                scan_epoch += 1
                for gate_client in project_gates.values():
                    gate_client.scan_locators.clear()
                pending_scans.update(scan_clients)
                scan_in_progress = bool(pending_scans) or bool(scan_backlog)
                scan_reason = "nightly"
                backup_pending = True
                next_scan = monotonic_now
                last_night = now.date()
                if config.get("archive_enabled") is True:
                    nightly_archive.schedule()
            if maintenance.backup:
                try:
                    store.backup()
                    backup_pending = False
                except Exception:
                    print("FLOW attention: backup-failed", file=sys.stderr, flush=True)
            if monotonic_now >= next_report:
                report()
                next_report = monotonic_now + 60
                try:
                    print(queue_report(store.queue_stats(), scan_backlog, pending_scans,
                                       scan_results is not None), flush=True)
                except sqlite3.OperationalError as error:
                    _pause_busy_queue(error, stop)
                    continue
                except OSError:
                    if postgres_controller is None:
                        raise
                    print("FLOW attention: queue-report-unavailable", file=sys.stderr, flush=True)
            if rate_limits.issue_reads_paused():
                if maintenance.backup and backup_pending:
                    next_scan = monotonic_now + 60
                stop.wait(1)
                continue
            if maintenance.collect:
                scan_results = collect_in_background(store, scan_clients, sorted(pending_scans), stop,
                                                     startup=scan_reason == "startup")
                scan_results_epoch = scan_epoch
            if maintenance.advance_deadline:
                next_scan = time.monotonic() + 60
            if scan_results is not None:
                scan_results = drain_scan_results(scan_results, clients, pending_scans, scan_backlog,
                                                  collection_epoch=scan_results_epoch, current_epoch=scan_epoch,
                                                  project_gates=project_gates)
            try:
                row = next_row()
            except PostgresQueueError:
                print("FLOW attention: queue-read-unavailable", file=sys.stderr, flush=True)
                stop.wait(1)
                continue
            except (sqlite3.OperationalError, direct.QueueBusy) as error:
                _pause_busy_queue(error, stop)
                continue

            def work_plan():
                return plan_work(ready_issue=row is not None, scan_backlog=bool(scan_backlog),
                                 pending_scans=bool(pending_scans), backup_pending=backup_pending,
                                 collecting=scan_results is not None)

            work = work_plan()
            if work == "stage" or (scan_backlog and rotation.scan_due() and row and row["foreground"]):
                try:
                    if scan_backlog.peek()[0] in children:
                        repo, number = scan_backlog.peek()
                        children[repo].stage(number)
                        scan_backlog.popleft()
                    else:
                        stage_one(sqlite_store if release else store, scan_backlog)
                    row = next_row()
                except Exception as error:
                    if _is_queue_busy(error):
                        _pause_busy_queue(error, stop)
                        continue
                    print("FLOW attention: reconciliation-failed", file=sys.stderr, flush=True)
                    stop.wait(1)
                work = work_plan()
            if scan_in_progress and not pending_scans and not scan_backlog and scan_results is None:
                print("FLOW scan: " + scan_reason + " candidates queued", flush=True)
                scan_in_progress = False
            # Archive follows reconciliation and runs only without ready issue work.
            if work == "archive" and nightly_archive.step():
                continue
            if row is None:
                if native_ingress:
                    server.wait(1)
                else:
                    stop.wait(1)
                continue
            rotation.served(row)
            project = clients.get(row["repository_id"])
            try:
                if postgres_controller is not None and not release and row["repository_id"] not in children:
                    raise RuntimeError("Issue outside the PostgreSQL worker fleet")
                if project is None:
                    if sqlite_store is None or row["repository_id"] in selected_direct:
                        raise RuntimeError("Unknown direct worker project")
                    sqlite_store.block(row["repository_id"], row["issue_number"], row["generation"], "unknown-project")
                    continue
                client, enrolled_at, authors, pr_flow = project
                print("FLOW worker: step started", flush=True)
                step_started = time.monotonic()
                work = 'event' if row['foreground'] else 'background'
                with worker_step(work, row['repository_id']) as step:
                    if row["repository_id"] in children:
                        result = children[row["repository_id"]].perform()
                        print("FLOW direct: " + json.dumps(dict(repository_id=row["repository_id"],
                            rust=result.get("rust", {}), broker=result.get("broker", {}))), flush=True)
                        if result["kind"] == "refused":
                            raise RuntimeError("Direct worker refused")
                    elif engine is not None and row["repository_id"] == owner:
                        result = engine.process(store, client, row, enrolled_at, authors, pr_flow)
                    else:
                        result = process_one(sqlite_store, client, enrolled_at=enrolled_at, trusted_authors=authors, row=row,
                                             pr_flow=pr_flow, rust_repository_id=selected)
                    step.finish(result)
            except (sqlite3.OperationalError, direct.QueueBusy) as error:
                # The next turn reselects persisted work and follows the
                # existing uncertain-write recovery. Never replay this call.
                _pause_busy_queue(error, stop)
                continue
            print("FLOW worker: step seconds=" + str(round(time.monotonic() - step_started, 1)), flush=True)
            if result["kind"] in ("read-failed", "blocked", "write-uncertain", "awaiting-card"):
                # No issue IDs, response bodies, tokens or comment contents.
                if result["kind"] == "read-failed":
                    report_read_failure(result)
                else:
                    print("FLOW attention: " + result["kind"], file=sys.stderr, flush=True)
            if result["kind"] in ("rescan", "read-failed", "waiting"):
                stop.wait(1)
    finally:
        if postgres_controller is not None and server is not None:
            # Keep PostgreSQL repository leases until all accepted requests
            # have either committed and answered or failed.
            stop.set()
            if thread is not None and thread.is_alive():
                server.shutdown()
                thread.join(timeout=10)
            server.server_close()
            server = None
        children.close()
        if engine is not None:
            engine.close()
        stop.set()
        wake_admission.set()
        if admission_thread is not None:
            admission_thread.join(timeout=30)
        if promotion_thread is not None:
            promotion_thread.join(timeout=10)
        if deployment_thread is not None:
            deployment_thread.join(timeout=30)
        if server is not None:
            if thread is not None and thread.is_alive():
                server.shutdown()
                thread.join(timeout=10)
            server.server_close()
        if runtime_queue is not None:
            runtime_queue.close_runtime_queue()
        os.close(fd)


def operations(config, args, *, release=None):
    state = Path(config["state_path"])
    _private_directory(state.parent)
    info = os.stat(state, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe state")
    fd = _lock(str(state) + ".lock")
    try:
        store = Store(state)
        integration = {}
        if release is not None:
            from agf.controller.postgres_release import binding
            repositories = direct.owners(config)
            release.check(config, repositories, alternative_worker=False)
            if store.release_binding() != binding(release.store, repositories):
                raise ValueError("SQLite is not bound to this PostgreSQL release")
            integration = {"postgres": release.store, "test_binary": release.binary}
            store = release.store
        elif store.release_binding() is not None:
            raise ValueError("Use the PostgreSQL release recovery profile")
        if args.action == "inspect-native":
            print(json.dumps(dict(operations=store.inspect_native(), errors=store.errors(),
                                  history=store.history(args.operation) if args.operation else [])))
            return
        owner = native.selection(config, selection(config))
        direct_id = direct.selection(config, owner or selection(config), postgres_test=release is not None)
        if args.action == "downgrade-native":
            if owner is not None or direct_id is not None:
                raise ValueError("Disable worker first")
            store.downgrade()
            return
        if args.action == "quarantine-native" and not direct_id:
            raise ValueError("Direct owner required")
        if direct_id:
            repositories = direct.owners(config)
            op, = [o for o in store.inspect_native() if o["repo"] in repositories and o["id"] == args.operation
                   and o["revision"] == args.revision and o["live"] == args.generation and o["review"]
                   and o["due"] <= time.time()]
            direct_id = op["repo"]
            project, = [p for p in config["projects"] if p["repository_id"] == direct_id]
            if not args.ticket or args.ticket <= 0:
                raise ValueError("Missing change number")
            protected_token = project_gate.memory_token(config["project_token_path"], protected.profile(config))
            if args.action == "quarantine-native":
                if release is not None and op["repo"] == repositories[-1]:
                    raise ValueError("The pilot owner must stay eligible for SQLite rollback")
                if args.issue != op["num"]:
                    raise ValueError("Issue mismatch")
                child = direct.Direct(state,fd,project,None,project_token=protected_token,
                                      repositories=repositories, **integration)
                try:
                    reply = child.exchange(dict(action="quarantine",repo=direct_id,num=args.issue,
                        id=args.operation,revision=args.revision,live=args.generation,ticket=args.ticket))
                    if reply != {"kind":"quarantined"}:
                        raise ValueError("Not quarantined")
                    print("FLOW quarantine: unresolved; no replay")
                    return
                finally:
                    child.close()
            key = load_app_private_key(read_private_file(config["app_key_path"]))
            app_args = config["app_id"], config["installation_id"], direct_id, key
            pr = AppToken(*app_args,purpose="pr_handoff") if project.get("pr_flow_enabled") else None
            child = direct.Direct(state,fd,project,AppToken(*app_args),pr,
                                  project_token=protected_token, repositories=repositories, **integration)
            try:
                result = child.perform("confirm",key=dict(repository_id=direct_id,issue_number=op["num"],generation=args.generation),
                                       manual=dict(id=args.operation,revision=args.revision,live=args.generation,ticket=args.ticket))
                if result["kind"] != "rescan":
                    raise ValueError("Not confirmed")
                return
            finally:
                child.close()
        if not owner or not args.ticket or args.ticket <= 0:
            raise ValueError("Missing owner or change number")
        op, = [o for o in store.inspect_native() if o["repo"] == owner and o["id"] == args.operation
               and o["revision"] == args.revision and o["live"] == args.generation and o["review"]
               and o["due"] <= time.time()]
        store.bind_native(owner)
        store.enable_scheduling()
        project, = [p for p in config["projects"] if p["repository_id"] == owner]
        key = load_app_private_key(read_private_file(config["app_key_path"]))
        app = AppToken(config["app_id"], config["installation_id"], owner, key)
        token = Credential(read_private_file(config["project_token_path"]).decode().strip(), "project-pat")
        client = GitHub(repository_id=owner, owner=project["owner"], repository=project["repository"],
                        project_owner=project["project_owner"], project_number=project["project_number"],
                        app_token=app, project_token=token,
                        pr_flow_token=AppToken(config["app_id"], config["installation_id"], owner, key,
                                               purpose="pr_handoff") if project.get("pr_flow_enabled") else None)
        pr = dict(app_author_id=project["pr_flow_app_author_id"]) if project.get("pr_flow_enabled") else None
        engine = native.Worker(owner)
        try:
            result = engine.process(store, client, store.get(owner, op["num"]), project["enrolled_at"],
                                    frozenset(project["trusted_author_ids"]), pr,
                                    (args.operation, args.revision, args.generation, args.ticket))
            print(json.dumps(result))
            if result["kind"] != "rescan":
                raise ValueError("Still uncertain")
        finally:
            engine.close()
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description="Private agent-github-flow MVP service")
    parser.add_argument("action", choices=("initialize", "initialize-deployment", "migrate-v1", "run",
                                           "inspect-native", "confirm-native", "downgrade-native", "quarantine-native", "readiness-native",
                                           "prepare-postgres-release", "rollback-postgres-release",
                                           "workspace-ready-postgres-release"))
    parser.add_argument("--operation")
    parser.add_argument("--postgres-release-profile")
    parser.add_argument("--sqlite-target", type=Path)
    parser.add_argument("--postgres-migration-connection", type=Path)
    parser.add_argument("--workspace-repository", type=int, action="append")
    for flag in ("revision", "generation", "ticket", "issue"):
        parser.add_argument("--"+flag, type=int)
    parser.add_argument("config", help="Path to a private service-owned JSON config")
    args = parser.parse_args()
    try:
        profile = args.postgres_release_profile
        if profile and args.action not in ("run", "prepare-postgres-release", "rollback-postgres-release",
                                            "workspace-ready-postgres-release", "inspect-native",
                                            "confirm-native", "quarantine-native"):
            raise ValueError("PostgreSQL release profile does not apply to this action")
        config = _load(args.config, postgres_release=bool(profile))
        if args.action == "workspace-ready-postgres-release":
            if not profile:
                raise ValueError("Workspace query requires the PostgreSQL release profile")
            from agf.controller.postgres_release import ready_grants
            release = PostgresRelease.load(profile)
            repositories = direct.owners(config)
            release.check(config, repositories, alternative_worker=False)
            print(json.dumps(ready_grants(Store(Path(config["state_path"])), release.store,
                                          repositories, args.workspace_repository)))
            return
        if args.workspace_repository:
            raise ValueError("Unexpected workspace repository")
        if args.action in ("prepare-postgres-release", "rollback-postgres-release"):
            if not profile or args.sqlite_target is None or not args.sqlite_target.is_absolute():
                raise ValueError("PostgreSQL release needs a profile and a new absolute SQLite path")
            from agf.controller.postgres_release import prepare, rollback, check_selection
            repositories = direct.owners(config)
            check_selection(config, repositories, alternative_worker=False)
            moving = args.action == "prepare-postgres-release"
            migration_path = args.postgres_migration_connection
            if moving != (migration_path is not None) or (migration_path and not migration_path.is_absolute()):
                raise ValueError("Only PostgreSQL preparation requires a private migration connection")
            postgres = PostgresRelease.load(profile, migration_path=migration_path).store
            (prepare if moving else rollback)(Path(config["state_path"]), args.sqlite_target, postgres, repositories)
            print("FLOW PostgreSQL release state verified")
            return
        if args.sqlite_target is not None or args.postgres_migration_connection is not None:
            raise ValueError("Unexpected PostgreSQL migration argument")
        if args.action in ("initialize","initialize-deployment","migrate-v1") and protected.PROFILE in config:
            protected.check(direct.KEY in config, "unguarded-fallback")
        if direct.KEY in config and args.action in ("initialize","initialize-deployment","migrate-v1"):
            protected.readiness(config["project_token_path"], protected.profile(config))
        if args.action == "readiness-native":
            print("FLOW storage and process ready:", protected.readiness(config["project_token_path"], protected.profile(config)))
        elif args.action.endswith("-native"):
            operations(config, args, release=PostgresRelease.load(profile) if profile else None)
        elif args.action == "initialize":
            initialize(config)
        elif args.action == "initialize-deployment":
            path = config.get('deployment_state_path')
            if not isinstance(path, str):
                raise ValueError('Missing deployment state path')
            _private_directory(Path(path).parent)
            DeploymentState(path).initialize()
        elif args.action == "migrate-v1":
            migrate_v1(config)
        else:
            run(config, postgres_controller=PostgresRelease.load(profile) if profile else None)
    except protected.NotReady as exc:
        raise SystemExit("FLOW protection blocked: " + str(exc)) from None
    except Exception as exc:
        # Do not print file contents, tokens, paths or HTTP response bodies.
        raise SystemExit("FLOW service failed: " + type(exc).__name__) from None


if __name__ == "__main__":
    main()
