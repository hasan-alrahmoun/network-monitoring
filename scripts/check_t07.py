"""Reviewed T07 regression selection: skip WAL before fixture setup.

Never invoke the historical all-mode T06 benchmark from this runner.
"""

from pathlib import Path
import sqlite3
import sqlite3.dbapi2
import sys

import pytest


class DeleteOnly:
    def __init__(self):
        self.violations = []

    def pytest_configure(self, config):
        config.addinivalue_line("markers", "wal: requires WAL; excluded from DELETE-only verification")

    def pytest_sessionstart(self, session):
        self.original_connect = sqlite3.connect
        self.original_dbapi_connect = sqlite3.dbapi2.connect
        def connect(*args, **kwargs):
            db = self.original_connect(*args, **kwargs)
            def authorize(action, first, second, database, source):
                if (action == sqlite3.SQLITE_PRAGMA and (first or "").lower() == "journal_mode"
                        and (second or "").lower() == "wal"):
                    self.violations.append("WAL request blocked before journal mode change")
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            try:
                db.set_authorizer(authorize)
            except BaseException:
                db.close()
                raise
            return db
        sqlite3.connect = sqlite3.dbapi2.connect = connect

    def pytest_collection_modifyitems(self, items):
        for item in items:
            parameters = getattr(getattr(item, "callspec", None), "params", {})
            if item.get_closest_marker("wal") or any(
                isinstance(value, str) and value.upper() == "WAL" for value in parameters.values()
            ):
                item.add_marker(pytest.mark.skip(reason="WAL prohibited on SQLite 3.50.4; DELETE-only T07 regression"))

    def pytest_sessionfinish(self, session, exitstatus):
        sqlite3.connect = self.original_connect
        sqlite3.dbapi2.connect = self.original_dbapi_connect
        if self.violations:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            reporter = session.config.pluginmanager.get_plugin("terminalreporter")
            if reporter:
                reporter.write_sep("!", f"SQLite safety violation: {len(self.violations)} blocked WAL request(s)")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.exit(pytest.main([str(root / "tests"), "-W", "error", "-ra"]))
