"""A future unmarked WAL test cannot pass by catching the denied request."""

import subprocess
import os
import sys
from pathlib import Path


def test_new_wal_test_is_discovered_and_denied(tmp_path):
    test_file = tmp_path / "test_future_database.py"
    database = tmp_path / "future.sqlite"
    test_file.write_text(
        "import sqlite3, pytest\nfrom contextlib import closing\n"
        "def test_unmarked_future_journal_request():\n"
        f"    with closing(sqlite3.connect({str(database)!r})) as db:\n"
        "        with pytest.raises(sqlite3.DatabaseError):\n"
        "            db.execute('PRAGMA journal_mode=WAL')\n", encoding="utf-8")
    runner = Path(__file__).resolve().parents[1] / "scripts" / "check_t07.py"
    code = (
        "import importlib.util,pytest,sys; "
        "spec=importlib.util.spec_from_file_location('safe',sys.argv[1]); "
        "module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); "
        "raise SystemExit(pytest.main([sys.argv[2],'-q','-W','error'],plugins=[module.DeleteOnly()]))"
    )
    completed = subprocess.run([sys.executable, "-c", code, str(runner), str(test_file)],
                               capture_output=True, text=True, timeout=30, cwd=tmp_path,
                               env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert "1 passed" in completed.stdout  # Test caught the denial, but safety still fails the run.
    assert "SQLite safety violation: 1 blocked WAL request(s)" in completed.stdout
    # The authorizer denied the request before mode change; no WAL was opened.
    assert not database.exists() or database.read_bytes()[18:20] != b"\x02\x02"
    assert not Path(str(database) + "-wal").exists()
