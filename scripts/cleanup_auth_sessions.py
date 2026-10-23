"""Explicit offline session cleanup: at most 100 rows/batch and 10 batches."""
import argparse
import sys

from network_monitoring.infrastructure.auth.maintenance import cleanup_sessions, open_maintenance_engine


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'Invalid arguments. Supply --database ABSOLUTE_PATH and --batches 1..10; use --help.\n')


def batch_count(value):
    if value not in {str(n) for n in range(1, 11)}:
        raise argparse.ArgumentTypeError('invalid batch count')
    return int(value)


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--database', required=True, help='Existing, explicitly migrated revision-0002 absolute path')
    parser.add_argument('--batches', type=batch_count, default=10, help='Integer 1..10; default 10')
    args = parser.parse_args(argv)
    engine = None
    try:
        engine = open_maintenance_engine(args.database)
        deleted = cleanup_sessions(engine, batches=args.batches)
        print(f'Session cleanup complete: {deleted} rows deleted.')
        return 0
    except KeyboardInterrupt:
        print('Cleanup interrupted; earlier batches may have committed. Retry explicitly after checking locks.', file=sys.stderr)
        return 130
    except Exception:
        print('Cleanup unavailable; earlier batches may have committed. Verify revision, access and locks before retrying.', file=sys.stderr)
        return 4
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
