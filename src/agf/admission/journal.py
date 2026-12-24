"""Durable one-attempt marker for a PR merge with an uncertain response."""

import json
import os
import stat
from contextlib import closing
from pathlib import Path

from agf.admission.policy import SHA
from agf.controller.store import _positive


class CiRetryJournal:
    """Persist an individual rerun intent in the existing controller database."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with closing(self.store._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS admission_ci_retry (
                repository_id INTEGER NOT NULL,
                pr_number INTEGER NOT NULL,
                run_id INTEGER NOT NULL,
                run_attempt INTEGER NOT NULL,
                PRIMARY KEY (repository_id, run_id, run_attempt)
            )""")

    def reserve(self, repository_id, pr_number, run_id, attempt):
        key = tuple(_positive(value) for value in (repository_id, pr_number, run_id, attempt))
        with closing(self.store._connect()) as db, db:
            result = db.execute("INSERT OR IGNORE INTO admission_ci_retry VALUES (?, ?, ?, ?)", key)
            return result.rowcount == 1


class MergeJournal:
    def __init__(self, directory, repository_id):
        if type(repository_id) is not int or repository_id <= 0:
            raise ValueError("Invalid repository identity")
        self.directory = Path(directory)
        self.repository_id = repository_id

    def _path(self, number):
        if type(number) is not int or number <= 0:
            raise ValueError("Invalid PR number")
        return self.directory / f"admission-merge-{self.repository_id}-{number}.json"

    def begin(self, number, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError("Invalid merge head")
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "geteuid"):
            raise RuntimeError("Private POSIX state directory required")
        info = os.stat(self.directory, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe state directory")
        path = self._path(number)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as output:
                output.write(json.dumps({"pr": number, "head": sha}, separators=(",", ":")).encode("ascii"))
                output.flush()
                os.fsync(output.fileno())
            parent = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        finally:
            os.close(fd)

    def confirm_merged(self, number):
        """Caller must have freshly confirmed the PR was merged on GitHub."""
        path = self._path(number)
        info = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe merge marker")
        os.unlink(path)
        parent = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)

    def pending(self):
        """Read only markers owned by this repository from its private directory."""
        info = os.stat(self.directory, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe state directory")
        prefix = f"admission-merge-{self.repository_id}-"
        result = []
        for path in self.directory.glob(prefix + "*.json"):
            number_text = path.name[len(prefix):-5]
            if not number_text.isascii() or not number_text.isdigit() or int(number_text) <= 0:
                raise ValueError("Invalid merge marker name")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise ValueError("Unsafe merge marker")
                with os.fdopen(fd, "rb", closefd=False) as data:
                    raw = data.read(1025)
                if len(raw) > 1024:
                    raise ValueError("Invalid merge marker")
                item = json.loads(raw)
                if (not isinstance(item, dict) or item.get("pr") != int(number_text)
                        or not isinstance(item.get("head"), str) or not SHA.fullmatch(item["head"])):
                    raise ValueError("Invalid merge marker")
                result.append((item["pr"], item["head"]))
            finally:
                os.close(fd)
        return result
