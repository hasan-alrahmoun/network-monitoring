"""Explicit, interactive first-Administrator bootstrap; no credential arguments."""
import argparse
import getpass
import sys
import warnings

from network_monitoring.application.security import CredentialInputError, validate_password, validate_username
from network_monitoring.infrastructure.auth.maintenance import (
    BootstrapRefused, bootstrap_admin, open_maintenance_engine,
)
from network_monitoring.infrastructure.security.passwords import PasswordServiceError


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'Invalid arguments. Supply --database ABSOLUTE_PATH; use --help.\n')


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--database', required=True, help='Existing, explicitly migrated revision-0002 absolute path')
    args = parser.parse_args(argv)
    engine = None
    try:
        engine = open_maintenance_engine(args.database)
        username = validate_username(input('Username (preserved exactly): '))
        with warnings.catch_warnings():
            # Never allow getpass to fall back to echoed stdin.
            warnings.simplefilter('error', getpass.GetPassWarning)
            password = getpass.getpass('New password: ')
            confirmation = getpass.getpass('Confirm password: ')
        validate_password(password, new=True)
        if password != confirmation:
            print('Password confirmation does not match. No changes made.', file=sys.stderr)
            return 2
        bootstrap_admin(engine, username, password)
        print('First Administrator created. Both fixed roles are available.')
        return 0
    except CredentialInputError:
        print('Invalid username or password. Check the documented input limits.', file=sys.stderr)
        return 2
    except (EOFError, getpass.GetPassWarning):
        print('Hidden interactive terminal input is required. No changes made.', file=sys.stderr)
        return 2
    except BootstrapRefused:
        print('Bootstrap refused: a user already exists. Recovery is outside this tool.', file=sys.stderr)
        return 3
    except PasswordServiceError:
        print('Password service unavailable. No account changes made; retry explicitly after investigation.', file=sys.stderr)
        return 5
    except KeyboardInterrupt:
        print('Bootstrap interrupted. Check account state before an explicit retry.', file=sys.stderr)
        return 130
    except Exception:
        print('Database or bootstrap unavailable. Verify revision, access and locks before an explicit retry.', file=sys.stderr)
        return 4
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
