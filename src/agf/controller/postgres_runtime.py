"""Explicit dependencies for a PostgreSQL-backed controller on synthetic fixtures."""
import time
from dataclasses import dataclass
from pathlib import Path

from mvp_rate_limits import Credential
from agf.promotion.schedule import promotion_mode


@dataclass(frozen=True)
class Endpoint:
    port: int
    transport: object

    def __post_init__(self):
        if type(self.port) is not int or not 1 <= self.port <= 65535 or not callable(self.transport):
            raise ValueError("Expected an isolated GitHub fixture")


class FixtureToken:
    _value = "agf-postgres-synthetic-app-token"

    @property
    def _expires(self):
        return time.time() + 1800

    def __call__(self):
        return self._value


@dataclass(frozen=True)
class PostgresController:
    store: object
    endpoints: dict
    binary: Path
    native_ingress: bool = False

    def check(self, config, repositories, *, alternative_worker):
        projects = config["projects"]
        active = {p["repository_id"] for p in projects if p.get("status_enabled") is not False}
        if (alternative_worker or active != set(repositories) or active != set(self.endpoints)
                or config.get("archive_enabled") or config.get("deployment_state_path")
                or any(promotion_mode(p) != "paused" or p.get("admission_enabled")
                       or p.get("deployment_enabled") or p.get("archive_require_evidence")
                       for p in projects)):
            raise ValueError("Expected a PostgreSQL controller with isolated direct workers only")
        self.store.check_repositories(repositories)

    @staticmethod
    def token():
        return FixtureToken()

    @staticmethod
    def project_token():
        return Credential("agf-postgres-synthetic-project-token", "project-pat")