"""The SEcosystem-Next release profile and its disjoint SQLite fallback lane."""

import json
import os
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from mvp_credentials import read_private_file
from agf.controller.postgres import PostgresState
from agf.controller.store import Store
from agf.controller.postgres_migration import (
    TABLES, _stopped_sqlite, import_postgres, postgres_snapshot, publish_sqlite, restore_sqlite,
    snapshot_from_sqlite, sqlite_snapshot, sync_directory,
)


CANDIDATE = 1519280514
READY_GRANTS = """SELECT w.repository_id,w.issue_number,w.comment_id
    FROM {schema}workspace_ready w JOIN {schema}issues i USING(repository_id,issue_number)
    WHERE {scope} AND i.generation=w.generation AND i.completed_generation=w.generation
      AND i.comment_id=w.comment_id AND i.blocked_generation<w.generation
      AND i.uncertain_since IS NULL AND i.error_code IS NULL"""


def ready_grants(sqlite, release, repositories, requested):
    if not requested or any(type(repo) is not int or repo <= 0 for repo in requested):
        raise ValueError("Invalid workspace repository scope")
    if sqlite.release_binding() != binding(release, repositories):
        raise ValueError("SQLite is not bound to this PostgreSQL release")
    remote = set(requested) & set(repositories)
    local = set(requested) - remote
    rows = release.ready_grants(sorted(remote)) if remote else []
    if local:
        condition = "w.repository_id IN (" + ",".join("?" for _ in local) + ")"
        sql = READY_GRANTS.format(schema="", scope=condition)
        with closing(sqlite._connect()) as db:
            rows.extend(list(row) for row in db.execute(sql, sorted(local)))
    return sorted(rows, key=lambda row: row[2])


def scope(snapshot):
    return {row["repository_id"] for row in snapshot["tables"]["project_boundaries"]}


def project_snapshot(snapshot, repositories):
    tables = snapshot["tables"]
    positions = {row["position"] for row in tables["work_queue"] if row["repository_id"] in repositories}
    selected = {
        table: [row for row in tables[table]
                if (row["position"] in positions if table == "queue_info"
                    else row.get("repository_id", row.get("repo")) in repositories)]
        for table in TABLES
    }
    return dict(snapshot, tables=selected)


def join_snapshots(local, remote):
    local_scope, remote_scope = scope(local), scope(remote)
    if (local_scope & remote_scope or project_snapshot(local, local_scope) != local
            or project_snapshot(remote, remote_scope) != remote):
        raise ValueError("Unassigned or overlapping SQLite and PostgreSQL queue records")
    left, right = local["tables"], remote["tables"]
    queue_offset = local["next_position"] - 1
    log_offset = max((row["log_position"] for row in left["native_log"]), default=0)

    def remap(table, row):
        if table in ("work_queue", "queue_info"):
            return dict(row, position=row["position"] + queue_offset)
        if table == "native_log":
            return dict(row, log_position=row["log_position"] + log_offset)
        return row

    tables = {table: sorted(left[table] + [remap(table, row) for row in right[table]],
                            key=lambda row: tuple(row[column] for column in ordering))
              for table, ordering in TABLES.items()}
    return dict(version=max(local["version"], remote["version"]),
                next_position=queue_offset + remote["next_position"], tables=tables)


def binding(postgres, repositories):
    target = [postgres.environment[key] for key in ("PGHOST", "PGPORT", "PGDATABASE")]
    return json.dumps([*target, *sorted(repositories)], separators=(",", ":"))


def prepare(sqlite_source, sqlite_target, postgres, repositories):
    if os.path.lexists(sqlite_target):
        raise FileExistsError(sqlite_target)
    with _stopped_sqlite(sqlite_source) as source:
        snapshot = snapshot_from_sqlite(source)
        owners = scope(snapshot)
        repositories = set(repositories)
        if not repositories < owners or project_snapshot(snapshot, owners) != snapshot:
            raise ValueError("Expected separate and fully assigned Rust and SQLite repositories")
        local = project_snapshot(snapshot, owners - repositories)
        if local["tables"]["native_ops"] or any(row["event"] == "quarantine" for row in local["tables"]["native_log"]):
            raise ValueError("SQLite fallback contains a native recovery fence")
        # A failed import must never leave a launchable local half of the profile.
        with tempfile.TemporaryDirectory(prefix=".pg-release-prepare-", dir=sqlite_target.parent) as directory:
            staged = Path(directory) / "pilot.sqlite"
            publish_sqlite(source, staged, local, release_binding=binding(postgres, repositories))
            import_postgres(postgres, project_snapshot(snapshot, repositories))
            os.link(staged, sqlite_target)
            sync_directory(sqlite_target.parent)


def rollback(sqlite_source, sqlite_target, postgres, repositories):
    with _stopped_sqlite(sqlite_source) as source:
        local = snapshot_from_sqlite(source)
        if Store(sqlite_source).release_binding() != binding(postgres, repositories):
            raise ValueError("SQLite source is not bound to this PostgreSQL release")
        remote = postgres_snapshot(postgres)
        if scope(remote) != set(repositories):
            raise ValueError("PostgreSQL rollback repository scope differs")
        if (any(row["repo"] == CANDIDATE for row in remote["tables"]["native_ops"])
                or any(row["repo"] == CANDIDATE and row["event"] == "quarantine"
                       for row in remote["tables"]["native_log"])):
            raise ValueError("SEcosystem-Next has a native recovery fence")
        publish_sqlite(source, sqlite_target, join_snapshots(local, remote), clear_release_binding=True)


def check_selection(config, repositories, *, alternative_worker):
    projects = {p["repository_id"]: p for p in config["projects"] if p.get("status_enabled") is not False}
    candidate = projects.get(CANDIDATE, {})
    if (alternative_worker or len(repositories) != 7 or repositories[-1] != CANDIDATE
            or not set(repositories) < projects.keys()
            or (candidate.get("owner"), candidate.get("repository")) != ("OtisRed", "SEcosystem-Next")):
        raise ValueError("Invalid SEcosystem-Next pilot ownership")
    return projects


@dataclass(frozen=True)
class PostgresRelease:
    store: object
    binary: Path
    endpoints: dict | None = None
    project_reader: tuple[int, Path] | None = None
    project_reader_persistent: bool = False

    def reader_for(self, repository):
        if self.project_reader is not None and repository == self.project_reader[0]:
            return self.project_reader[1]
        return None

    def check(self, config, repositories, *, alternative_worker):
        projects = check_selection(config, repositories, alternative_worker=alternative_worker)
        if self.project_reader is not None and self.project_reader[0] not in repositories:
            raise ValueError("Projects reader requires a selected Rust worker")
        if self.endpoints is not None:
            from agf.promotion.schedule import promotion_mode
            if (self.store.release or set(self.endpoints) != set(projects) or config.get("archive_enabled")
                    or config.get("deployment_state_path")
                    or any(promotion_mode(p) != "paused" or p.get("admission_enabled")
                           or p.get("deployment_enabled") or p.get("archive_require_evidence")
                           for p in config["projects"])):
                raise ValueError("Release smoke requires isolated fixtures")
        else:
            if not self.store.release:
                raise ValueError("Expected release PostgreSQL database")
            self.store.check_runtime_role()
        self.store.check_repositories(repositories)

    @classmethod
    def load(cls, path, *, migration_path=None):
        profile = json.loads(read_private_file(path))
        pilot = profile.pop("project_reader", None)
        if set(profile) != {"binary", "worker_connection_path"}:
            raise ValueError("Invalid PostgreSQL release profile")
        if any(not isinstance(value, str) or not Path(value).is_absolute() for value in profile.values()):
            raise ValueError("PostgreSQL release profile requires absolute file paths")
        reader = None
        persistent = False
        if pilot is not None:
            if (not isinstance(pilot, dict)
                    or set(pilot) not in ({"repository_id", "binary"}, {"repository_id", "binary", "persistent"})
                    or type(pilot.get("persistent", False)) is not bool
                    or type(pilot["repository_id"]) is not int or pilot["repository_id"] <= 0
                    or not isinstance(pilot["binary"], str) or not Path(pilot["binary"]).is_absolute()):
                raise ValueError("Invalid single-repository Projects reader profile")
            reader = (pilot["repository_id"], Path(pilot["binary"]))
            persistent = pilot.get("persistent", False)
        worker = PostgresState(json.loads(read_private_file(profile["worker_connection_path"])), release=True)
        if migration_path is None:
            return cls(worker, Path(profile["binary"]), project_reader=reader, project_reader_persistent=persistent)
        migration = PostgresState(json.loads(read_private_file(migration_path)), release=True, migration=True)
        for key in ("PGHOST", "PGPORT", "PGDATABASE", "PGSSLROOTCERT"):
            if worker.environment[key] != migration.environment[key]:
                raise ValueError("Migration and release PostgreSQL targets differ")
        return cls(migration, Path(profile["binary"]), project_reader=reader, project_reader_persistent=persistent)


class ReleaseQueue:
    def __init__(self, sqlite, postgres, owners):
        self.sqlite, self.postgres, self.owners = sqlite, postgres, frozenset(owners)

    def check(self, active):
        registered = self.sqlite.repository_boundaries()
        if (self.sqlite.release_binding() != binding(self.postgres, self.owners)
                or self.owners & registered or not (set(active) - self.owners) <= registered):
            raise ValueError("SQLite pilot boundaries overlap or are incomplete")

    def lane(self, repo):
        return self.postgres if repo in self.owners else self.sqlite

    def enqueue(self, repo, number):
        return self.lane(repo).enqueue(repo, number)

    def enqueue_now(self, repo, number):
        if repo in self.owners:
            return self.postgres.enqueue(repo, number)
        return self.sqlite.enqueue_now(repo, number)

    def startup_proofs(self, repo):
        return self.lane(repo).startup_proofs(repo)

    def known_issue_numbers(self, repo):
        return self.lane(repo).known_issue_numbers(repo)

    def pick(self, rotation, children):
        preferred, recent_live, recent_scan = rotation

        def priority(row):
            repository = row["repository_id"]
            recent = recent_live if row["foreground"] else recent_scan
            return row["foreground"] != preferred, repository <= recent, repository

        native = children.pick(rotation, self.postgres)
        local = self.sqlite.next_pending(rotation)
        if (native and native["repository_id"] not in self.owners
                or local and local["repository_id"] in self.owners):
            raise RuntimeError("Issue returned by a queue without ownership")
        choices = [row for row in (native, local) if row is not None]
        return min(choices, key=priority, default=None)

    def queue_stats(self):
        local = self.sqlite.queue_stats()
        remote = self.postgres.queue_stats()
        return local[0] + remote[0], max(local[1], remote[1]), local[2] + remote[2]

    def backup(self):
        # The Windows workspace reader consumes one SQLite snapshot. The
        # repositories in each lane are disjoint, so their snapshots compose.
        target = self.sqlite.path.with_name(self.sqlite.path.name + ".backup")
        with tempfile.TemporaryDirectory(prefix=".pg-release-backup-", dir=target.parent) as directory:
            local, combined = (Path(directory) / name for name in ("local.sqlite", "combined.sqlite"))
            self.sqlite.backup(target=local)
            joined = join_snapshots(sqlite_snapshot(local), postgres_snapshot(self.postgres, stopped=False))
            restore_sqlite(local, combined, joined)
            os.replace(combined, target)
            sync_directory(target.parent)
