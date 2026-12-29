CREATE TABLE IF NOT EXISTS native_ops(
        repo INTEGER, num INTEGER, id TEXT UNIQUE NOT NULL, revision INTEGER NOT NULL,
        due REAL NOT NULL, review INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(repo,num));
CREATE TABLE IF NOT EXISTS native_log(
        repo INTEGER, num INTEGER, id TEXT, revision INTEGER, event TEXT, at REAL, payload TEXT,
        PRIMARY KEY(id,revision));
CREATE TRIGGER IF NOT EXISTS native_barrier BEFORE UPDATE ON issues
        WHEN EXISTS (SELECT 1 FROM native_ops WHERE repo=OLD.repository_id AND num=OLD.issue_number)
        AND (NEW.error_code IS NOT OLD.error_code OR NEW.retry_after IS NULL OR NEW.retry_after<253402300799
             OR NEW.completed_generation!=OLD.completed_generation OR NEW.blocked_generation!=OLD.blocked_generation
             OR NEW.uncertain_since IS NOT OLD.uncertain_since)
        BEGIN SELECT RAISE(ABORT,'active operation'); END;
CREATE INDEX IF NOT EXISTS native_history ON native_log(repo,num,event);
CREATE TABLE IF NOT EXISTS direct_budget(repo INTEGER PRIMARY KEY, until_time INTEGER NOT NULL);
PRAGMA user_version=14;
