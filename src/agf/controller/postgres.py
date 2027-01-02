"""PostgreSQL state shared by the test controller and its direct workers."""
import json
import subprocess
import os
from pathlib import Path
from selectors import DefaultSelector
import tempfile
from threading import Lock
from time import monotonic


class PostgresQueueError(OSError):
    """The queue query failed and may have reached PostgreSQL."""


def _wait_for_queue_result(operation, socket, deadline):
    """Drive psycopg's nonblocking operation with a client-side deadline."""
    try:
        if monotonic() >= deadline:
            raise TimeoutError("PostgreSQL queue response deadline")
        waiting_for = next(operation)
        with DefaultSelector() as selector:
            while True:
                left = deadline - monotonic()
                if left <= 0:
                    raise TimeoutError("PostgreSQL queue response deadline")
                selector.register(socket, waiting_for)
                events = selector.select(left)
                selector.unregister(socket)
                if not events or monotonic() >= deadline:
                    raise TimeoutError("PostgreSQL queue response deadline")
                waiting_for = operation.send(events[0][1])
    except StopIteration as result:
        return result.value
    finally:
        operation.close()


def _queue_driver():
    import psycopg

    class DeadlineConnection(psycopg.Connection):
        def wait(self, operation, *args, **kwargs):
            return _wait_for_queue_result(operation, self.pgconn.socket, self.queue_deadline)

    return DeadlineConnection.connect, psycopg.Error


class QueueConnection:
    """One bounded, reusable session for a queue access path."""

    def __init__(self, connect, driver_error, environment):
        self.connect = connect
        self.driver_error = driver_error
        self.options = {
            "host": environment["PGHOST"],
            "port": environment["PGPORT"],
            "dbname": environment["PGDATABASE"],
            "user": environment["PGUSER"],
            "password": environment["PGPASSWORD"],
            "sslmode": environment["PGSSLMODE"],
            "sslrootcert": environment["PGSSLROOTCERT"],
            "connect_timeout": environment["PGCONNECT_TIMEOUT"],
            "options": environment["PGOPTIONS"],
            "keepalives_idle": 8,
            "keepalives_interval": 3,
            "keepalives_count": 2,
            "tcp_user_timeout": 10000,
            "autocommit": True,
        }
        self.lock = Lock()
        self.connection = None

    def query(self, sql, parameters):
        if not self.lock.acquire(timeout=2):
            raise PostgresQueueError("AGF PostgreSQL queue session is busy")
        try:
            deadline = monotonic() + 14
            if self.connection is None or self.connection.closed:
                self.connection = self.connect(**self.options)
            self.connection.queue_deadline = deadline
            with self.connection.cursor() as cursor:
                cursor.execute(sql, parameters or None)
                row = cursor.fetchone()
                return row[0] if row else ""
        except (self.driver_error, OSError):
            self._disconnect()
            # A failed response may follow a committed write. Leave delivery
            # reconciliation to the caller and reconnect on its next request.
            raise PostgresQueueError("AGF PostgreSQL queue query failed") from None
        finally:
            self.lock.release()

    def _disconnect(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def close(self):
        with self.lock:
            self._disconnect()


class PostgresState:
    """Restrict the mixed Python/Rust profile to the dedicated AGF database."""

    _KEYS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLROOTCERT")

    def __init__(self, environment, *, release=False, migration=False):
        self.backup_path = None
        self._queue_reader = self._queue_writer = None
        self.release = release
        self.environment = {key: environment[key] for key in self._KEYS}
        database = self.environment["PGDATABASE"]
        prefix = "agf_queue_release_" if release else "agf_queue_test_"
        suffix = database.removeprefix(prefix)
        if (self.environment["PGHOST"] != "mws03.mikr.us"
                or not database.startswith(prefix) or not suffix.isascii() or not suffix.isdecimal()
                or environment.get("PGSSLMODE") != "verify-full"
                or (release and self.environment["PGUSER"] != database + ("_owner" if migration else "_worker"))):
            raise ValueError("Invalid AGF PostgreSQL profile")
        self.environment.update(PGSSLMODE="verify-full", PGCONNECT_TIMEOUT="8",
                                PGOPTIONS="-c statement_timeout=10000 -c lock_timeout=1500 -c synchronous_commit=on")

    def enable_runtime_queue(self):
        if self._queue_reader is not None:
            raise RuntimeError("PostgreSQL runtime queue already enabled")
        connect, driver_error = _queue_driver()
        self._queue_reader = QueueConnection(connect, driver_error, self.environment)
        self._queue_writer = QueueConnection(connect, driver_error, self.environment)

    def close_runtime_queue(self):
        if self._queue_reader is not None:
            self._queue_writer.close()
            self._queue_reader.close()

    def _queue_query(self, sql, *, write=False, **parameters):
        session = self._queue_writer if write else self._queue_reader
        if session is None:
            return self._query(sql, **parameters)
        # These placeholders belong to AGF's static queue statements. Keep
        # values separate for both the maintenance CLI and the Python driver.
        for key in parameters:
            sql = sql.replace(f":'{key}'", f"%({key})s")
        return session.query(sql, parameters)

    def _query(self, sql, **parameters):
        args = ["/usr/bin/psql", "-XAtqw", "-v", "ON_ERROR_STOP=1"]
        for key, value in parameters.items():
            args.extend(("-v", f"{key}={value}"))
        try:
            proc = subprocess.run(args, input=sql, env=self.environment, text=True,
                                  capture_output=True, timeout=14)
        except subprocess.TimeoutExpired as exc:
            raise OSError("AGF PostgreSQL query timed out") from exc
        if proc.returncode:
            raise OSError("AGF PostgreSQL query failed")
        return proc.stdout.strip()

    def enqueue(self, repo, number):
        if type(repo) is not int or type(number) is not int or min(repo, number) < 1:
            raise ValueError("Invalid issue")
        self._queue_query("SELECT agf_direct.enqueue_live(:'repo'::bigint, :'number'::bigint);",
                          write=True, repo=repo, number=number)

    def get(self, repo, number):
        row = self._queue_query("""SELECT to_jsonb(issues)::text FROM agf_direct.issues
                             WHERE repository_id=:'repo'::bigint AND issue_number=:'number'::bigint;""",
                          repo=repo, number=number)
        return json.loads(row) if row else None

    def operation(self, repo, number, identity, revision):
        row = self._query(
            """SELECT json_build_array(payload,generation,error_code)
               FROM agf_direct.native_ops JOIN agf_direct.issues
                 ON repo=repository_id AND num=issue_number
               WHERE repo=:'repo'::bigint AND num=:'number'::bigint
                 AND id=:'identity' AND revision=:'revision'::bigint;""",
            repo=repo, number=number, identity=identity, revision=revision,
        )
        return json.loads(row) if row else None

    def check_runtime_role(self):
        valid = self._query("""SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
            AND NOT has_database_privilege(current_user,current_database(),'CREATE')
            AND NOT has_schema_privilege(current_user,'agf_direct','CREATE')
            AND has_schema_privilege(current_user,'agf_direct','USAGE')
            AND (SELECT NOT pg_has_role(r.oid,datdba,'MEMBER') FROM pg_database WHERE datname=current_database())
            AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())
            FROM pg_roles r WHERE rolname=current_user;""")
        if valid != "t":
            raise ValueError("Unsafe PostgreSQL release worker privileges")

    def ready_grants(self, repositories):
        from agf.controller.postgres_release import READY_GRANTS
        sql = READY_GRANTS.format(schema="agf_direct.", scope="w.repository_id=ANY(:'repositories'::bigint[])")
        raw = self._query("SELECT coalesce(json_agg(row_to_json(ready)),'[]') FROM (" + sql + ") ready;",
                          repositories="{" + ",".join(map(str, repositories)) + "}")
        return [[item[key] for key in ("repository_id", "issue_number", "comment_id")] for item in json.loads(raw)]

    def inspect_native(self):
        raw = self._query("""SELECT coalesce(json_agg(payload::jsonb||jsonb_build_object('live',generation)),'[]')
            FROM agf_direct.native_ops JOIN agf_direct.issues ON repo=repository_id AND num=issue_number;""")
        return json.loads(raw)

    def errors(self):
        return json.loads(self._query("""SELECT coalesce(json_agg(row_to_json(issue)),'[]') FROM (
            SELECT repository_id,issue_number,error_code FROM agf_direct.issues
            WHERE error_code IS NOT NULL) issue;"""))

    def history(self, identity):
        return json.loads(self._query("""SELECT coalesce(json_agg(json_build_object(
            'event',event,'at',at,'operation',payload::jsonb) ORDER BY revision),'[]')
            FROM agf_direct.native_log WHERE id=:'identity';""", identity=identity))

    def register_boundary(self, repo, enrolled):
        known = self._query("""SELECT enrolled_at FROM agf_direct.project_boundaries
                              WHERE repository_id=:'repo'::bigint;""", repo=repo)
        if known != enrolled:
            raise ValueError("PostgreSQL project boundary differs from the imported state")

    def check_repositories(self, repositories):
        rows = self._query("""SELECT repository_id FROM agf_direct.project_boundaries
                              ORDER BY repository_id;""")
        if tuple(map(int, rows.splitlines())) != tuple(sorted(repositories)):
            raise ValueError("PostgreSQL repository scope differs from the controller")

    def known_issue_numbers(self, repo):
        rows = self._query("""SELECT issue_number FROM agf_direct.issues
                              WHERE repository_id=:'repo'::bigint;""", repo=repo)
        return set(map(int, rows.splitlines()))

    def startup_proofs(self, repo):
        rows = self._query("""SELECT json_build_array(i.issue_number,p.version)
          FROM agf_direct.issues i JOIN agf_direct.scan_proofs p USING(repository_id,issue_number,generation)
          WHERE i.repository_id=:'repo'::bigint AND generation=completed_generation
            AND generation>blocked_generation AND uncertain_since IS NULL
            AND comment_id IS NULL AND reopen_id IS NULL AND error_code IS NULL
            AND checked > extract(epoch FROM clock_timestamp()) - 86400
            AND checked <= extract(epoch FROM clock_timestamp());""", repo=repo)
        return dict(json.loads(line) for line in rows.splitlines())

    def queue_stats(self):
        return tuple(json.loads(self._queue_query("""
          SELECT json_build_array(count(*),
              coalesce(greatest(0, trunc(extract(epoch FROM clock_timestamp()) - min(queued_at))),0)::bigint,
              count(*)-count(queued_at))::text
          FROM agf_direct.work_queue LEFT JOIN agf_direct.queue_info USING(position);""")))

    def backup(self):
        if self.backup_path is None:
            raise ValueError("PostgreSQL backup path is not configured")
        from agf.controller.postgres_migration import postgres_snapshot, sync_directory
        target = Path(self.backup_path)
        snapshot = postgres_snapshot(self, stopped=False)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as file:
                temporary = Path(file.name)
                json.dump(snapshot, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
            sync_directory(target.parent)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)