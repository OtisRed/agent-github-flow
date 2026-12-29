"""SQLite side of the native broker. Never hold a transaction over IPC or HTTP."""
import json
import os
from contextlib import closing


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS native_ops(
        repo INTEGER, num INTEGER, id TEXT UNIQUE NOT NULL, revision INTEGER NOT NULL,
        due REAL NOT NULL, review INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(repo,num))""")
    db.execute("""CREATE TABLE IF NOT EXISTS native_log(
        repo INTEGER, num INTEGER, id TEXT, revision INTEGER, event TEXT, at REAL, payload TEXT,
        PRIMARY KEY(id,revision))""")
    db.execute("CREATE INDEX IF NOT EXISTS native_history ON native_log(repo,num,event)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS native_barrier BEFORE UPDATE ON issues
        WHEN EXISTS (SELECT 1 FROM native_ops WHERE repo=OLD.repository_id AND num=OLD.issue_number)
        AND (NEW.error_code IS NOT OLD.error_code OR NEW.retry_after IS NULL OR NEW.retry_after<253402300799
             OR NEW.completed_generation!=OLD.completed_generation OR NEW.blocked_generation!=OLD.blocked_generation
             OR NEW.uncertain_since IS NOT OLD.uncertain_since)
        BEGIN SELECT RAISE(ABORT,'active operation'); END""")
    db.execute("PRAGMA user_version=12")


def check(value):
    if not value:
        raise ValueError("Native fence or revision mismatch")


def current(db, key):
    row = db.execute("SELECT payload FROM native_ops WHERE repo=? AND num=?", key).fetchone()
    return json.loads(row[0]) if row else None


def save(db, op, event, now, *, finish=False):
    key = op["repo"], op["num"]
    old = current(db, key)
    if old:
        check((old["id"], old["revision"]) == (op["id"], op["revision"]))
        db.execute("DELETE FROM native_ops WHERE repo=? AND num=?", key)
    else:
        check(op["revision"] == 0)
    op["revision"] += 1
    data = json.dumps(op, sort_keys=True)
    if not finish:
        db.execute("INSERT INTO native_ops VALUES (?,?,?,?,?,?,?)",
                   (*key, op["id"], op["revision"], op["due"], op["review"], data))
    db.execute("INSERT INTO native_log VALUES (?,?,?,?,?,?,?)",
               (*key, op["id"], op["revision"], event, now, data))


def prepare(db, key, generation, kind, binding, now):
    check(db.execute("PRAGMA user_version").fetchone()[0] in (12,13,14))
    count = db.execute("""SELECT count(*) FROM native_log WHERE repo=? AND num=?
        AND event='replan' AND json_extract(payload,'$.generation')=?""", (*key, generation)).fetchone()[0]
    op = dict(binding, repo=key[0], num=key[1], generation=generation, kind=kind,
              id=os.urandom(32).hex(), revision=0, attempt=0, replans=count,
              phase="prepared", review=False, due=now+120)
    save(db, op, "prepared", now)
    return op


class Journal:
    def direct_schema(self):
        with closing(self._connect()) as db:
            return db.execute("PRAGMA user_version").fetchone()[0] in (14,16)

    def fallback_fenced(self, repo, num):
        with closing(self._connect()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (14,16):
                return False
            return bool(db.execute("""SELECT 1 FROM native_ops WHERE repo=? AND num=?
                UNION ALL SELECT 1 FROM native_log WHERE repo=? AND num=? AND event='quarantine'
                LIMIT 1""",(repo,num,repo,num)).fetchone())

    def guarded(self):
        with closing(self._connect()) as db:
            return db.execute("PRAGMA user_version").fetchone()[0] in (12,13,14,16)

    def history(self, identity):
        with closing(self._connect()) as db:
            return [dict(event=r[0], at=r[1], operation=json.loads(r[2])) for r in db.execute(
                "SELECT event,at,payload FROM native_log WHERE id=? ORDER BY revision", (identity,))]

    def inspect_native(self):
        with closing(self._connect()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (12,13,14,16):
                return []
            return [dict(json.loads(r[0]), live=r[1]) for r in db.execute("""SELECT payload,generation
                FROM native_ops JOIN issues ON repo=repository_id AND num=issue_number ORDER BY repo,num""")]

    def downgrade(self):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check(db.execute("PRAGMA user_version").fetchone()[0] in (12,13,14))
            check(not db.execute("SELECT 1 FROM native_log WHERE event='quarantine' LIMIT 1").fetchone())
            check(not db.execute("SELECT 1 FROM native_ops LIMIT 1").fetchone())
            check(not db.execute("""SELECT 1 FROM issues WHERE uncertain_since IS NOT NULL
                OR error_code GLOB 'v1[1234]-*' OR retry_after>=253402300799
                OR generation>max(completed_generation,blocked_generation) LIMIT 1""").fetchone())
            check(not db.execute("SELECT 1 FROM work_queue LIMIT 1").fetchone())
            db.execute("PRAGMA user_version=2")

    def arm(self, op):
        key = op["repo"], op["num"]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check(current(db, key) == op and op["phase"] == "prepared" and not op["attempt"])
            check(db.execute("""SELECT 1 FROM issues WHERE repository_id=? AND issue_number=?
                AND generation=? AND error_code=?""", (*key, op["generation"], "v12-"+op["kind"])).fetchone())
            op["phase"] = "sent"
            op["due"] = self.clock()+120
            save(db, op, "armed", self.clock())

    def claim(self, row, manual=None):
        key = row["repository_id"], row["issue_number"]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            op = current(db, key)
            now = self.clock()
            check(op and key[0] == self.native_repository and now >= op["due"])
            live = db.execute("SELECT generation FROM issues WHERE repository_id=? AND issue_number=?", key).fetchone()[0]
            check(live == row["generation"] and live >= op["generation"])
            op["live"] = live
            op["manual"] = manual is not None
            if manual:
                check(manual[:3] == (op["id"], op["revision"], live) and op["review"])
                op.update(actor=os.geteuid(), ticket=manual[3])
            else:
                check(not op["review"] and op["attempt"] < 3)
                op["attempt"] += 1
            op["review"] = op["attempt"] >= 3 or op["manual"]
            op["due"] = now + (120 if op["attempt"] == 1 else 300)
            save(db, op, "operator" if manual else "read", now)
            return op

    def record(self, op, event, *, delay=0, proof=None):
        key = op["repo"], op["num"]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check(current(db, key) == op and key[0] == self.native_repository)
            now = self.clock()
            live = db.execute("SELECT generation FROM issues WHERE repository_id=? AND issue_number=?", key).fetchone()[0]
            if live != op.get("live", live):
                event = "generation-changed"
            done = event in ("receipt", "observed", "observed-newer", "replan", "superseded")
            if done:
                observed = event in ("receipt", "observed", "observed-newer")
                if event == "receipt":
                    check(op["phase"] == "sent" and not op["attempt"])
                elif observed:
                    check(proof and len(proof) == 2 and proof[0] == proof[1] and proof[0][0] == op["effect"])
                else:
                    check(op["phase"] == "prepared" and op["attempt"] > 0)
                save(db, dict(op, evidence=proof), event, now, finish=True)
                check(db.execute("""UPDATE issues SET error_code=NULL,retry_after=NULL,
                    comment_id=coalesce(CASE WHEN ? THEN uncertain_comment_id END,comment_id),
                    comment_digest=coalesce(CASE WHEN ? THEN uncertain_comment_digest END,comment_digest),
                    uncertain_since=NULL,uncertain_generation=NULL,uncertain_target=NULL,
                    uncertain_comment_id=NULL,uncertain_comment_digest=NULL
                    WHERE repository_id=? AND issue_number=? AND generation>=? AND error_code=?""",
                    (observed, observed, *key, op["generation"], "v12-"+op["kind"])).rowcount == 1)
                if event != "receipt":
                    self._requeue(db, key)
            op.update(due=max(op["due"], now+delay), evidence=proof, review=op["review"] or event=="review")
            if not done:
                save(db, op, event, now)
            return done
