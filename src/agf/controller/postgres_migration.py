"""Snapshot and move the AGF direct queue while its controller is stopped."""
import fcntl
import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


TABLES = {
    "project_boundaries": ("repository_id",),
    "issues": ("repository_id", "issue_number"),
    "work_queue": ("position",),
    "queue_info": ("position",),
    "workspace_ready": ("repository_id", "issue_number"),
    "scan_proofs": ("repository_id", "issue_number"),
    "native_ops": ("repo", "num"),
    "native_log": ("log_position",),
    "direct_budget": ("repo",),
}
APPLICATION_ID = 0x4147464D
RELEASE_MARKER = "agf_postgres_release_binding"


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate(snapshot):
    if (snapshot.get("version") not in (14, 16) or set(snapshot.get("tables", ())) != set(TABLES)
            or type(snapshot.get("next_position")) is not int or snapshot["next_position"] < 1):
        raise ValueError("Invalid AGF queue snapshot")
    queues = snapshot["tables"]["work_queue"]
    if any(type(row["position"]) is not int or not 0 < row["position"] < snapshot["next_position"] for row in queues):
        raise ValueError("Invalid AGF queue sequence")
    audit = snapshot["tables"]["native_log"]
    positions = [entry["log_position"] for entry in audit]
    if positions != sorted(set(positions)) or any(type(pos) is not int or pos < 1 for pos in positions):
        raise ValueError("Invalid AGF operation history")
    return snapshot


@contextmanager
def _stopped_sqlite(source):
    lock = os.open(str(source) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                raise ValueError("Invalid AGF SQLite source")
            yield db
    finally:
        os.close(lock)


def sqlite_snapshot(source):
    source = Path(source)
    with _stopped_sqlite(source) as db:
        return snapshot_from_sqlite(db)


def snapshot_from_sqlite(db):
    db.row_factory = sqlite3.Row
    with db:
        db.execute("BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (14, 16):
            raise ValueError("Expected a direct SQLite schema")
        high_water = db.execute("SELECT seq FROM sqlite_sequence WHERE name='work_queue'").fetchone()
        tables = {}
        for table, ordering in TABLES.items():
            selection = "rowid AS log_position,*" if table == "native_log" else "*"
            tables[table] = [dict(row) for row in db.execute(
                f"SELECT {selection} FROM {table} ORDER BY {','.join(ordering)}"
            )]
        return _validate(dict(version=version, next_position=1 + (high_water[0] if high_water else 0), tables=tables))


def postgres_snapshot(store, *, stopped=True):
    # Acquire stopped-export leases before the snapshot starts. The same
    # psql session holds the locks until its result is complete.
    # An online backup reserves the observed sequence high-water defensively,
    # because a concurrently allocated position must never be reused.
    tables = []
    for table, ordering in TABLES.items():
        tables.append(f"""'{table}', coalesce((SELECT json_agg(row_to_json(t) ORDER BY {','.join('t.'+k for k in ordering)})
                          FROM agf_direct.{table} AS t),'[]'::json)""")
    locks = """
      DO $$ DECLARE repo_id bigint; BEGIN
        FOR repo_id IN SELECT repository_id FROM agf_direct.project_boundaries ORDER BY repository_id LOOP
          IF NOT pg_try_advisory_lock(-repo_id) THEN RAISE EXCEPTION 'AGF worker still active'; END IF;
        END LOOP;
      END $$;
    """ if stopped else ""
    result = store._query(
        locks + "BEGIN ISOLATION LEVEL REPEATABLE READ; " + """
        SELECT json_build_object('version',(SELECT version FROM agf_direct.backend_version),
          'next_position',(SELECT last_value + CASE WHEN is_called THEN 1 ELSE 0 END
                           FROM agf_direct.work_queue_position_seq),
          'tables',json_build_object(""" + ",".join(tables) + ")); COMMIT;"
    )
    return _validate(json.loads(result))


def _literal(value):
    if value is None:
        return "NULL"
    if type(value) in (int, float):
        return json.dumps(value, allow_nan=False)
    if type(value) is str:
        # Encode text instead of composing quoted SQL values from issue data.
        return "convert_from(decode('" + value.encode("utf-8").hex() + "','hex'),'UTF8')"
    raise ValueError("Unsupported AGF database value")


def import_postgres(store, snapshot):
    snapshot = _validate(snapshot)
    # Insert column names only from the destination schema. Application data
    # goes over stdin, never in the child process arguments.
    cols = json.loads(store._query("""
      SELECT json_object_agg(table_name,columns)
      FROM (SELECT table_name,json_agg(column_name ORDER BY ordinal_position) columns
            FROM information_schema.columns WHERE table_schema='agf_direct' GROUP BY table_name) s;
    """))
    statements = ["BEGIN", "LOCK TABLE " + ",".join("agf_direct." + name for name in TABLES) + " IN ACCESS EXCLUSIVE MODE"]
    collision = " OR ".join(f"EXISTS(SELECT 1 FROM agf_direct.{table})" for table in TABLES)
    statements.append(f"DO $$ BEGIN IF {collision} THEN RAISE EXCEPTION 'AGF destination is not empty'; END IF; END $$")
    for table, rows in snapshot["tables"].items():
        columns = cols[table]
        if any(not col.isascii() or not col.replace("_", "").isalnum() for col in columns):
            raise ValueError("Unexpected AGF destination columns")
        for row in rows:
            if set(row) != set(columns):
                raise ValueError("AGF destination columns differ")
            override = " OVERRIDING SYSTEM VALUE" if table == "native_log" else ""
            statements.append(f"INSERT INTO agf_direct.{table} ({','.join(columns)}){override} VALUES("
                              + ",".join(_literal(row[col]) for col in columns) + ")")
    log_next = 1 + max((row["log_position"] for row in snapshot["tables"]["native_log"]), default=0)
    statements.extend([
        f"ALTER SEQUENCE agf_direct.work_queue_position_seq RESTART WITH {snapshot['next_position']}",
        f"ALTER SEQUENCE agf_direct.native_log_log_position_seq RESTART WITH {log_next}",
        f"UPDATE agf_direct.backend_version SET version={snapshot['version']}",
        "COMMIT",
    ])
    store._query(";\n".join(statements) + ";")
    if postgres_snapshot(store) != snapshot:
        raise ValueError("PostgreSQL import did not preserve the AGF snapshot")


def restore_sqlite(template, destination, snapshot, *, release_binding=None, clear_release_binding=False):
    with _stopped_sqlite(Path(template)) as source:
        publish_sqlite(source, destination, snapshot, release_binding=release_binding,
                       clear_release_binding=clear_release_binding)


def publish_sqlite(source, destination, snapshot, *, release_binding=None, clear_release_binding=False):
    """Preserve unrelated SQLite tables and publish a new, checked database."""
    destination = Path(destination)
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    snapshot = _validate(snapshot)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".agf-restore-", dir=destination.parent, delete=False) as file:
            temporary = Path(file.name)
        with closing(sqlite3.connect(temporary)) as target:
            source.backup(target)
            with target:
                target.execute("BEGIN IMMEDIATE")
                for table in reversed(TABLES):
                    target.execute(f"DELETE FROM {table}")
                for table, rows in snapshot["tables"].items():
                    columns = [col[1] for col in target.execute(f"PRAGMA table_info({table})")]
                    source_keys = columns
                    if table == "native_log":
                        columns = ["rowid", *columns]
                        source_keys = ["log_position", *source_keys]
                    if any(set(row) != set(source_keys) for row in rows):
                        raise ValueError("SQLite template columns differ from the snapshot")
                    target.executemany(f"INSERT INTO {table} ({','.join(columns)}) VALUES "
                                       f"({','.join('?' for _ in columns)})",
                                       ([row[key] for key in source_keys] for row in rows))
                target.execute("DELETE FROM sqlite_sequence WHERE name='work_queue'")
                target.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('work_queue',?)",
                               (snapshot["next_position"] - 1,))
                if release_binding is not None:
                    target.execute(f"CREATE TABLE {RELEASE_MARKER} (binding TEXT NOT NULL)")
                    target.execute(f"INSERT INTO {RELEASE_MARKER} VALUES (?)", (release_binding,))
                elif clear_release_binding:
                    target.execute(f"DROP TABLE {RELEASE_MARKER}")
                target.execute(f"PRAGMA user_version={snapshot['version']}")
        # Keep the existing source and any unrelated data. Validate the new
        # database before the exclusive link exposes it to the caller.
        if sqlite_snapshot(temporary) != snapshot:
            raise ValueError("SQLite restore did not preserve the AGF snapshot")
        with temporary.open("rb") as output:
            os.fsync(output.fileno())
        os.link(temporary, destination)
        sync_directory(destination.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
            Path(str(temporary) + ".lock").unlink(missing_ok=True)