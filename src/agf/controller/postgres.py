"""PostgreSQL state shared by the test controller and its direct workers."""
import json
import subprocess
import os
from pathlib import Path
import tempfile


class PostgresState:
    """Restrict the mixed Python/Rust profile to the dedicated AGF database."""

    _KEYS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLROOTCERT")

    def __init__(self, environment):
        self.backup_path = None
        self.environment = {key: environment[key] for key in self._KEYS}
        if (
            self.environment["PGHOST"] != "mws03.mikr.us"
            or not self.environment["PGDATABASE"].startswith("agf_queue_test_")
            or environment.get("PGSSLMODE") != "verify-full"
        ):
            raise ValueError("Invalid AGF PostgreSQL integration profile")
        self.environment.update(PGSSLMODE="verify-full", PGCONNECT_TIMEOUT="8",
                                PGOPTIONS="-c statement_timeout=10000 -c lock_timeout=1500 -c synchronous_commit=on")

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
        self._query("SELECT agf_direct.enqueue_live(:'repo'::bigint, :'number'::bigint);",
                    repo=repo, number=number)

    def get(self, repo, number):
        row = self._query("""SELECT to_jsonb(issues) FROM agf_direct.issues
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
        return tuple(json.loads(self._query("""
          SELECT json_build_array(count(*),
              coalesce(greatest(0, trunc(extract(epoch FROM clock_timestamp()) - min(queued_at))),0)::bigint,
              count(*)-count(queued_at))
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