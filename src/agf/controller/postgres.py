"""PostgreSQL state shared by the test controller and its direct workers."""
import json
import subprocess


class PostgresState:
    """Restrict the mixed Python/Rust profile to the dedicated AGF database."""

    _KEYS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLROOTCERT")

    def __init__(self, environment):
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