"""Fail early if a development installation lacks required test dependencies."""

from importlib import import_module
from importlib.metadata import version

DEPENDENCIES = {"pytest": "pytest", "httpx2": "httpx2", "sqlalchemy": "SQLAlchemy",
                "alembic": "alembic", "pysnmp": "pysnmp", "icmplib": "icmplib",
                "argon2": "argon2-cffi", "_argon2_cffi_bindings": "argon2-cffi-bindings",
                "cffi": "cffi", "pycparser": "pycparser", "cryptography": "cryptography"}


def check():
    for module, distribution in DEPENDENCIES.items():
        import_module(module)
        print(f"{distribution}=={version(distribution)}: importable")


if __name__ == "__main__":
    check()
