"""Small SQLite store for the MVP controller; it does not perform GitHub I/O.

The receiver and the single worker must use the same protected database. A
pending generation is acknowledged only after processing, so a crash or an
event arriving during work cannot silently acknowledge the newer event.
"""
from agf.controller import journal
import os
import re
import sqlite3
import tempfile
import time
import hashlib
import hmac
from contextlib import closing
from pathlib import Path

APPLICATION_ID = 0x4147464D
SCHEMA_VERSION = 2
UNCERTAIN_WAIT_SECONDS = 120
# Old readers see a future deadline, never a permission to repeat a v11 effect.
NATIVE_FENCE = 253402300799


def sqlite_busy(error):
    """Match SQLite's primary BUSY code, including its extended variants."""
    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(error, sqlite3.OperationalError) and code is not None and (code & 0xFF) == sqlite3.SQLITE_BUSY

QUEUE_SQL = """CREATE TABLE work_queue (
    position INTEGER PRIMARY KEY AUTOINCREMENT,
    repository_id INTEGER NOT NULL,
    issue_number INTEGER NOT NULL,
    UNIQUE (repository_id, issue_number)
)"""


def _positive(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Expected a positive integer identifier")
    return value


def _checkpoint(comment_id, comment_digest):
    if (comment_id is None) != (comment_digest is None):
        raise ValueError("Incomplete checkpoint")
    if comment_id is not None:
        _positive(comment_id)
        if (not isinstance(comment_digest, str) or len(comment_digest) != 64
                or any(c not in '0123456789abcdef' for c in comment_digest)):
            raise ValueError("Invalid checkpoint digest")


def comment_digest(body, updated_at=None):
    """Hash exact API text and its update time without persisting the text."""
    if not isinstance(body, str):
        raise ValueError("Invalid comment body")
    if updated_at is not None and not isinstance(updated_at, str):
        raise ValueError("Invalid update time")
    value = body.encode("utf-8") if updated_at is None else updated_at.encode("utf-8") + b"\0" + body.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def checkpoint_status(expected_id, expected_digest, comment):
    """Check the tracked comment after a complete authenticated API read.

    `comment` is None when the tracked ID is absent from that complete read.
    A caller must not treat a failed or incomplete read as an absent comment.
    """
    _checkpoint(expected_id, expected_digest)
    if expected_id is None:
        return "not-initialized"
    if comment is None:
        return "missing"
    if (not isinstance(comment, dict) or type(comment.get("id")) is not int or comment.get("id") != expected_id
            or not isinstance(comment.get("body"), str)):
        return "invalid-read"
    try:
        actual = comment_digest(comment["body"], comment.get("updated_at"))
    except UnicodeError:
        return "invalid-read"
    return "unchanged" if hmac.compare_digest(expected_digest, actual) else "changed"


class Store(journal.Journal):
    """A store with explicit initialization; a missing database is an error."""

    def __init__(self, path, *, clock=time.time):
        self.path = Path(path).absolute()
        self.clock = clock
        self.scheduled = False
        self.native_repository = None
        self.live_worker = None

    def initialize(self):
        """Create once, explicitly. Never use this to recover lost state."""
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        # If initialization is interrupted, leave the incomplete file in place:
        # opening it will fail rather than silently treating it as fresh state.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.execute("""CREATE TABLE issues (
                repository_id INTEGER NOT NULL,
                issue_number INTEGER NOT NULL,
                generation INTEGER NOT NULL DEFAULT 0,
                completed_generation INTEGER NOT NULL DEFAULT 0,
                blocked_generation INTEGER NOT NULL DEFAULT 0,
                error_code TEXT,
                retry_after REAL,
                comment_id INTEGER,
                comment_digest TEXT,
                reopen_id INTEGER,
                uncertain_since REAL,
                uncertain_target TEXT,
                uncertain_generation INTEGER,
                uncertain_comment_id INTEGER,
                uncertain_comment_digest TEXT,
                PRIMARY KEY (repository_id, issue_number),
                CHECK (generation >= completed_generation),
                CHECK (generation >= blocked_generation),
                CHECK ((comment_id IS NULL) = (comment_digest IS NULL)),
                CHECK ((uncertain_since IS NULL) = (uncertain_target IS NULL)),
                CHECK ((uncertain_since IS NULL) = (uncertain_generation IS NULL)),
                CHECK ((uncertain_comment_id IS NULL) = (uncertain_comment_digest IS NULL)),
                CHECK (uncertain_since IS NOT NULL OR uncertain_comment_id IS NULL)
            )""")
            db.execute("""CREATE TABLE project_boundaries (
                repository_id INTEGER PRIMARY KEY,
                enrolled_at TEXT NOT NULL
            )""")
            db.execute(QUEUE_SQL)

    def migrate_v1(self):
        """Explicitly upgrade an existing v1 database while the service is stopped.

        Previously queued work has no recorded arrival order. Give those rows a
        deterministic starting order, preserving all issue and checkpoint data.
        The caller owns the exclusive service lock and a verified backup.
        """
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or db.execute("PRAGMA user_version").fetchone()[0] != 1
                    or db.execute("PRAGMA quick_check").fetchone()[0] != "ok"):
                raise ValueError("Expected an intact MVP v1 database")
            db.execute(QUEUE_SQL)
            db.execute("""INSERT INTO work_queue (repository_id, issue_number)
                SELECT repository_id, issue_number FROM issues
                WHERE generation > completed_generation AND generation > blocked_generation
                ORDER BY repository_id, issue_number""")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _connect(self, *, timeout=10):
        # mode=rw is essential: an absent state file must never be recreated.
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=timeout)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or db.execute("PRAGMA user_version").fetchone()[0] not in (SCHEMA_VERSION, 12, 13, 14, 16)):
                raise ValueError("Unknown or incomplete MVP database")
            return db
        except BaseException:
            db.close()
            raise

    def enable_scheduling(self):
        """Add optional metadata under the service lock. Old v2 readers ignore it."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS queue_info (
                position INTEGER PRIMARY KEY, live INTEGER NOT NULL, queued_at REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_ready (
                repository_id INTEGER NOT NULL, issue_number INTEGER NOT NULL,
                generation INTEGER NOT NULL, comment_id INTEGER NOT NULL,
                PRIMARY KEY(repository_id, issue_number))""")
            db.execute("""CREATE TABLE IF NOT EXISTS scan_proofs (
                repository_id INTEGER NOT NULL, issue_number INTEGER NOT NULL,
                generation INTEGER NOT NULL, version TEXT NOT NULL, checked REAL NOT NULL,
                PRIMARY KEY(repository_id, issue_number))""")
            now = self.clock()
            db.execute("DELETE FROM scan_proofs WHERE checked <= ? OR checked > ?", (now - 86400, now))
            # A rollback may have drained entries without updating this table.
            db.execute("DELETE FROM queue_info WHERE position NOT IN (SELECT position FROM work_queue)")
        self.scheduled = True

    def _queue(self, db, key, live):
        db.execute("INSERT OR IGNORE INTO work_queue (repository_id, issue_number) VALUES (?, ?)", key)
        if self.scheduled:
            db.execute("""INSERT INTO queue_info(position, live, queued_at)
                SELECT position, ?, ? FROM work_queue WHERE repository_id=? AND issue_number=?
                ON CONFLICT(position) DO UPDATE SET live=max(live, excluded.live)""",
                       (int(live), self.clock(), *key))

    def queue_stats(self):
        with closing(self._connect()) as db:
            size, oldest, unknown = db.execute("""SELECT count(*), min(queued_at),
                count(*) - count(queued_at) FROM work_queue LEFT JOIN queue_info USING(position)""").fetchone()
        age = max(0, int(self.clock() - oldest)) if oldest is not None else 0
        return size, age, unknown

    def enqueue(self, repository_id, issue_number, *, scan=False):
        """Commit a wakeup before the caller returns a successful response."""
        key = (_positive(repository_id), _positive(issue_number))
        worker = self.live_worker
        if not scan and worker is not None and worker.wake(*key):
            return
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO issues (repository_id, issue_number, generation)
                          VALUES (?, ?, 1)
                          ON CONFLICT (repository_id, issue_number)
                          DO UPDATE SET generation = generation + 1,
                            retry_after = CASE WHEN generation > completed_generation
                              AND generation > blocked_generation THEN retry_after ELSE NULL END""", key)
            self._queue(db, key, not scan)

    def register_boundary(self, repository_id, enrolled_at):
        """Fix the onboarding boundary on first registration; never move it silently."""
        _positive(repository_id)
        if not isinstance(enrolled_at, str) or not enrolled_at:
            raise ValueError("Invalid onboarding boundary")
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO project_boundaries VALUES (?, ?)", (repository_id, enrolled_at))
            stored = db.execute("SELECT enrolled_at FROM project_boundaries WHERE repository_id=?", (repository_id,)).fetchone()
            if stored is None or stored[0] != enrolled_at:
                raise ValueError("Onboarding boundary changed")

    def backup(self, *, target=None):
        """Atomically replace one private local snapshot using SQLite backup."""
        if target is None:
            target = self.path.with_name(self.path.name + ".backup")
        fd, temporary = tempfile.mkstemp(prefix=".flow-backup-", dir=self.path.parent)
        os.close(fd)
        try:
            with closing(self._connect()) as source, closing(sqlite3.connect(temporary)) as destination:
                source.backup(destination)
                if (destination.execute("PRAGMA quick_check").fetchone()[0] != "ok"
                        or destination.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                        or destination.execute("PRAGMA user_version").fetchone()[0] not in (SCHEMA_VERSION, 12, 13, 14, 16)):
                    raise ValueError("Invalid backup")
            with open(temporary, "rb+") as output:
                os.fsync(output.fileno())
            os.replace(temporary, target)
            if os.name == "posix":
                parent = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def next_pending(self, rotation=None):
        """Return a generation to inspect; only one worker may call this."""
        with closing(self._connect()) as db, db:
            now = self.clock()
            ready = """ FROM work_queue JOIN issues USING (repository_id, issue_number)
                WHERE generation > completed_generation AND generation > blocked_generation
                  AND (uncertain_since IS NULL OR uncertain_since <= ?)
                  AND (retry_after IS NULL OR retry_after <= ?"""
            args = (now - UNCERTAIN_WAIT_SECONDS, now)
            if self.native_repository:
                ready += """ OR (repository_id=? AND EXISTS (SELECT 1 FROM native_ops
                    WHERE repo=issues.repository_id AND num=issues.issue_number AND due<=? AND review=0))"""
                args += (self.native_repository, now)
            ready += ")"
            if db.execute("PRAGMA user_version").fetchone()[0] == 16:
                ready += """ AND NOT EXISTS (SELECT 1 FROM native_log
                    WHERE repo=issues.repository_id AND num=issues.issue_number AND event='quarantine')"""
            if rotation is None:
                row = db.execute("SELECT issues.*" + ready + " ORDER BY position LIMIT 1", args).fetchone()
            else:
                row = db.execute("""WITH ready AS (SELECT issues.*, position """ + ready + """)
                    SELECT ready.*, coalesce(live, 0) AS foreground FROM ready
                    LEFT JOIN queue_info USING(position)
                    ORDER BY (coalesce(live, 0) = ?) DESC,
                      (repository_id <= CASE WHEN live THEN ? ELSE ? END), repository_id, position
                    LIMIT 1""", (*args, *rotation)).fetchone()
            return dict(row) if row else None

    def _requeue(self, db, key):
        """Move pending work behind currently waiting issues in one transaction."""
        if self.scheduled:
            previous = db.execute("SELECT position FROM work_queue WHERE repository_id=? AND issue_number=?",
                                  key).fetchone()
        db.execute("DELETE FROM work_queue WHERE repository_id=? AND issue_number=?", key)
        db.execute("""INSERT INTO work_queue (repository_id, issue_number)
            SELECT repository_id, issue_number FROM issues
            WHERE repository_id=? AND issue_number=?
              AND generation > completed_generation AND generation > blocked_generation""", key)

        if self.scheduled and previous:
            current = db.execute("SELECT position FROM work_queue WHERE repository_id=? AND issue_number=?",
                                 key).fetchone()
            if current:
                db.execute("UPDATE queue_info SET position=? WHERE position=?", (current[0], previous[0]))
            else:
                db.execute("DELETE FROM queue_info WHERE position=?", (previous[0],))

    def yield_turn(self, repository_id, issue_number):
        """Rescan a changed snapshot after other issues already waiting."""
        key = (_positive(repository_id), _positive(issue_number))
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._requeue(db, key)

    def get(self, repository_id, issue_number):
        key = (_positive(repository_id), _positive(issue_number))
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT * FROM issues WHERE repository_id=? AND issue_number=?", key).fetchone()
            return dict(row) if row else None

    def startup_proofs(self, repository_id):
        """Only recent completed work, never pending events or tracked history."""
        if not self.scheduled:
            return {}
        now = self.clock()
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT issue_number, version FROM issues i
                JOIN scan_proofs p USING(repository_id, issue_number, generation)
                WHERE repository_id=? AND generation=completed_generation
                  AND generation>blocked_generation AND uncertain_since IS NULL
                  AND comment_id IS NULL AND reopen_id IS NULL AND error_code IS NULL
                  AND checked > ? AND checked <= ?""", (_positive(repository_id), now - 86400, now))
            return {number: version for number, version in rows}

    def release_binding(self):
        from agf.controller.postgres_migration import RELEASE_MARKER
        with closing(self._connect()) as db:
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (RELEASE_MARKER,)).fetchone():
                return None
            row, = db.execute(f"SELECT binding FROM {RELEASE_MARKER}")
            return row[0]

    def repository_boundaries(self):
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute("SELECT repository_id FROM project_boundaries")}

    def known_issue_numbers(self, repository_id):
        """Preserve every recorded issue during a bulk reconciliation scan."""
        with closing(self._connect()) as db, db:
            rows = db.execute("SELECT issue_number FROM issues WHERE repository_id=?",
                              (_positive(repository_id),)).fetchall()
            return {row[0] for row in rows}

    def defer(self, repository_id, issue_number, seconds=60):
        """Delay a transient failure so it cannot starve unrelated issues."""
        key = (_positive(repository_id), _positive(issue_number))
        if type(seconds) is not int or not 1 <= seconds <= 3600:
            raise ValueError("Invalid retry delay")
        with closing(self._connect()) as db, db:
            result = db.execute("""UPDATE issues SET retry_after=CASE WHEN retry_after>=? THEN ? ELSE 0 END + ?
                                WHERE repository_id=? AND issue_number=?""",
                                (NATIVE_FENCE, NATIVE_FENCE, self.clock() + seconds, *key))
            if result.rowcount != 1:
                raise ValueError("Unknown issue")

    def enqueue_now(self, repository_id, issue_number):
        """Queue a confirmed local write and immediately re-read its outcome."""
        key = (_positive(repository_id), _positive(issue_number))
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE issues SET generation=generation+1,
                                   retry_after=CASE WHEN retry_after>=? THEN retry_after END
                                   WHERE repository_id=? AND issue_number=?""", (NATIVE_FENCE, *key))
            if result.rowcount != 1:
                raise ValueError("Unknown issue")
            self._queue(db, key, True)

    def block(self, repository_id, issue_number, generation, error_code):
        """Record a problem without starving other issues or hiding new events."""
        key = (_positive(repository_id), _positive(issue_number))
        _positive(generation)
        if not isinstance(error_code, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", error_code):
            raise ValueError("Invalid error code")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE issues SET blocked_generation=?, error_code=?
                WHERE repository_id=? AND issue_number=? AND completed_generation < ?
                  AND blocked_generation < ? AND generation >= ?""",
                (generation, error_code, *key, generation, generation, generation))
            if result.rowcount != 1:
                raise ValueError("Invalid blocked generation")
            self._requeue(db, key)

    def errors(self):
        """Return private identifiers and sanitized codes for operator visibility."""
        with closing(self._connect()) as db, db:
            return [dict(row) for row in db.execute("""SELECT repository_id, issue_number, error_code
                FROM issues WHERE error_code IS NOT NULL ORDER BY repository_id, issue_number""")]

    def begin_status_write(self, repository_id, issue_number, generation, target, *, comment_id=None, comment_digest=None):
        """Persist uncertainty before the caller sends a status mutation."""
        key = (_positive(repository_id), _positive(issue_number))
        _positive(generation)
        _checkpoint(comment_id, comment_digest)
        if not isinstance(target, str) or not target or len(target) > 128:
            raise ValueError("Invalid target")
        with closing(self._connect()) as db, db:
            result = db.execute("""UPDATE issues SET uncertain_since=?, uncertain_target=?,
                uncertain_generation=?, uncertain_comment_id=?, uncertain_comment_digest=?
                WHERE repository_id=? AND issue_number=? AND uncertain_since IS NULL
                  AND completed_generation < ? AND generation >= ? AND blocked_generation < ?""",
                (self.clock(), target, generation, comment_id, comment_digest, *key,
                 generation, generation, generation))
            if result.rowcount != 1:
                raise ValueError("No pending issue or existing uncertain write")

    def bind_native(self, repository_id):
        if repository_id is not None:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA user_version").fetchone()[0] in (13,14,16):
                    raise ValueError("Drain direct mode first")
                journal.install(db)
                pending = db.execute("""SELECT 1 FROM issues WHERE repository_id=?
                    AND (uncertain_since IS NOT NULL OR retry_after>=? OR error_code GLOB 'v1[12]-*')
                    AND NOT EXISTS (SELECT 1 FROM native_ops WHERE repo=repository_id AND num=issue_number)
                    LIMIT 1""", (_positive(repository_id), NATIVE_FENCE)).fetchone()
                if pending:
                    raise ValueError("Resolve legacy intents before v12")
        self.native_repository = repository_id

    def reserve_native(self, row, effect, decision=None, *, binding=None, nightly=False):
        """Compare-and-set against this exact pending generation before any remote mutation."""
        repo = row["repository_id"]
        if repo != self.native_repository or effect not in ("status", "handoff", "archive"):
            raise ValueError("Wrong owner")
        d = decision or {}
        _checkpoint(d.get("comment_id"), d.get("comment_digest"))
        status = effect == "status"
        if status != bool(d.get("status")):
            raise ValueError("Missing target")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if binding and db.execute("""SELECT 1 FROM native_log WHERE repo=? AND num=?
                    AND (event IN ('observed','observed-newer') OR (event='receipt'
                         AND (?='handoff' OR json_extract(payload,'$.generation')=?)))
                    AND json_extract(payload,'$.effect')=? AND json_extract(payload,'$.intent')=? LIMIT 1""",
                    (repo, row["issue_number"], effect, row["generation"],
                     binding.get("effect"), binding.get("intent"))).fetchone():
                if not nightly:
                    key = repo, row["issue_number"]
                    db.execute("""UPDATE issues SET blocked_generation=generation,error_code='recovered-input-regressed'
                        WHERE repository_id=? AND issue_number=? AND generation=? AND uncertain_since IS NULL
                        AND (retry_after IS NULL OR retry_after<?)""", (*key, row["generation"], NATIVE_FENCE))
                    self._requeue(db, key)
                return False
            if nightly:
                key = repo, row["issue_number"]
                changed = db.execute("""UPDATE issues SET generation=generation+1 WHERE repository_id=?
                    AND issue_number=? AND generation=? AND generation=completed_generation
                    AND uncertain_since IS NULL AND error_code IS NULL AND retry_after IS NULL""",
                    (*key, row["generation"]))
                if not changed.rowcount:
                    return False
                row = dict(row, generation=row["generation"]+1)
                self._queue(db, key, False)
            result = db.execute("""UPDATE issues SET error_code=?, retry_after=?, uncertain_since=?,
                uncertain_generation=?, uncertain_target=?, uncertain_comment_id=?, uncertain_comment_digest=?
                WHERE repository_id=? AND issue_number=? AND generation=?
                AND generation>completed_generation AND generation>blocked_generation
                AND uncertain_since IS NULL AND (retry_after IS NULL OR retry_after<?)""",
                ("v12-" + effect, NATIVE_FENCE, self.clock() if status else None,
                 row["generation"] if status else None, d.get("status"), d.get("comment_id"), d.get("comment_digest"),
                 repo, row["issue_number"], row["generation"], NATIVE_FENCE))
            if not result.rowcount:
                return False
            if not binding:
                raise ValueError("Missing operation identity")
            return journal.prepare(db, (repo, row["issue_number"]), row["generation"], effect, binding, self.clock())

    def recovery_ready(self, repository_id, issue_number):
        """Time gate only; the caller must also re-read GitHub before retry."""
        key = (_positive(repository_id), _positive(issue_number))
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT uncertain_since FROM issues WHERE repository_id=? AND issue_number=?", key).fetchone()
            return bool(row and row[0] is not None and self.clock() - row[0] >= UNCERTAIN_WAIT_SECONDS)

    def resolve_status_write(self, repository_id, issue_number, *, target_observed):
        """Resolve only after the caller has freshly read the actual status.

        A confirmed target may be resolved immediately. Otherwise the 120s
        safety interval must have elapsed. The caller must still decide whether
        the freshly observed state warrants a retry; this method cannot verify
        the observation or prevent an exceptionally late request completing.
        """
        key = (_positive(repository_id), _positive(issue_number))
        if type(target_observed) is not bool:
            raise ValueError("Expected a verified observation")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT uncertain_since, error_code FROM issues
                WHERE repository_id=? AND issue_number=?""", key).fetchone()
            if row is None or row[0] is None:
                raise ValueError("No uncertain write")
            if row[1] in ("v11-status", "v12-status"):
                raise ValueError("Journal required")
            if not target_observed and self.clock() - row[0] < UNCERTAIN_WAIT_SECONDS:
                raise ValueError("Uncertain write is still within the waiting interval")
            result = db.execute("""UPDATE issues SET
                comment_id=CASE WHEN ? THEN COALESCE(uncertain_comment_id, comment_id) ELSE comment_id END,
                comment_digest=CASE WHEN ? THEN COALESCE(uncertain_comment_digest, comment_digest) ELSE comment_digest END,
                uncertain_since=NULL, uncertain_target=NULL, uncertain_generation=NULL,
                uncertain_comment_id=NULL, uncertain_comment_digest=NULL
                WHERE repository_id=? AND issue_number=? AND uncertain_since IS NOT NULL""",
                (target_observed, target_observed, *key))
            if result.rowcount != 1:
                raise ValueError("No uncertain write")

    def complete(self, repository_id, issue_number, generation, *, comment_id=None, comment_digest=None,
                 reopen_id=None, recheck=False, scan_version=None, workspace_ready=False):
        """Commit checked work and checkpoint, leaving newer wakeups pending."""
        key = (_positive(repository_id), _positive(issue_number))
        _positive(generation)
        _checkpoint(comment_id, comment_digest)
        if reopen_id is not None:
            _positive(reopen_id)
        if type(recheck) is not bool or (recheck and reopen_id is None):
            raise ValueError("Invalid reopen recheck")
        # A BUSY exit from the connection context rolls back the transaction.
        # Retry only this checkpoint, never the caller's external operation.
        for timeout in (10, 0.25):
            try:
                self._complete(key, generation, comment_id, comment_digest, reopen_id, recheck,
                               scan_version, workspace_ready, timeout=timeout)
                return
            except sqlite3.OperationalError as error:
                if timeout != 10 or not sqlite_busy(error):
                    raise
                time.sleep(0.05)

    def _complete(self, key, generation, comment_id, comment_digest, reopen_id, recheck,
                  scan_version, workspace_ready, *, timeout):
        repository_id = key[0]
        with closing(self._connect(timeout=timeout)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE issues SET completed_generation=?,
                comment_id=COALESCE(?, comment_id), comment_digest=COALESCE(?, comment_digest),
                reopen_id=COALESCE(?, reopen_id), generation=generation+?,
                error_code=NULL, retry_after=NULL
                WHERE repository_id=? AND issue_number=? AND completed_generation < ?
                  AND generation >= ? AND blocked_generation < ? AND uncertain_since IS NULL""",
                (generation, comment_id, comment_digest, reopen_id, int(recheck), *key,
                 generation, generation, generation))
            if result.rowcount != 1:
                raise ValueError("Invalid generation or uncertain write")
            if self.scheduled and repository_id in (
                1177770130, 1389497586, 1441717950, 1444254170,
                1445437304, 1450293166, 1462623765, 1465201818, 1519280514,
            ):
                if workspace_ready and comment_id and not recheck:
                    db.execute("INSERT OR REPLACE INTO workspace_ready VALUES (?, ?, ?, ?)",
                               (*key, generation, comment_id))
                else:
                    db.execute("DELETE FROM workspace_ready WHERE repository_id=? AND issue_number=?", key)
            if self.scheduled and scan_version:
                db.execute("INSERT OR REPLACE INTO scan_proofs VALUES (?, ?, ?, ?, ?)",
                           (*key, generation, scan_version, self.clock()))
            elif self.scheduled:
                db.execute("DELETE FROM scan_proofs WHERE repository_id=? AND issue_number=?", key)
            self._requeue(db, key)
