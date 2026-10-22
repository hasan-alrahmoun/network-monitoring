"""Apply DELETE-only safety to ordinary pytest as well as the safe runner."""

import importlib.util
from pathlib import Path


def pytest_configure(config):
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_t07.py"
    spec = importlib.util.spec_from_file_location("t07_sqlite_safety", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config.pluginmanager.register(module.DeleteOnly(), "t07-sqlite-safety")
