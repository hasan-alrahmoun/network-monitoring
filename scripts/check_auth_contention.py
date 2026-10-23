"""T08 P6 section 3.1 acceptance: real HTTP, disposable DELETE databases only.

No policy changes, retries, TLS/proxy, login calls or credential work in measured
requests. Stop on the FIRST failed per-run gate. Never use an operator database.
"""
import argparse
import asyncio
import base64
from collections import Counter
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import logging
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Lock, enumerate as threads
import time

from alembic import command
from alembic.config import Config
import httpx2 as httpx
from sqlalchemy import event, func, select

from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.sessions import SessionRepository
from network_monitoring.infrastructure.security.passwords import Argon2Passwords

REQUESTS = 1000
WARMUP = 100
CONCURRENCIES = (1, 5, 20)
REPETITIONS = 3
REQUEST_DEADLINE = 6
RUN_DEADLINE = 120
ROOT = Path(__file__).resolve().parents[1]


def percentiles(values):
    if not values:
        return {'p50_ms': None, 'p95_ms': None, 'p99_ms': None, 'max_ms': None}
    ordered = sorted(values)
    return {f'p{p}_ms': ordered[math.ceil(p/100*len(ordered))-1] for p in (50, 95, 99)} | {'max_ms': ordered[-1]}


def gates(run):
    """Exact approved gates, with failed/timeout results retained in statistics."""
    return {
        'completed_1000': run['attempted'] == run['completed'] == REQUESTS,
        'no_deadline_failure': not run['timeouts'] and not run['unfinished'] and not run['run_deadline'],
        'p95_le_250ms': run['overall']['p95_ms'] is not None and run['overall']['p95_ms'] <= 250,
        'p99_le_1000ms': run['overall']['p99_ms'] is not None and run['overall']['p99_ms'] <= 1000,
        'busy_le_1': run['busy_503'] <= 1,
        'zero_other_failures': run['unexpected_failures'] == 0,
        'session_invariants': run['database']['invariants_ok'],
        'integrity_ok': run['database']['integrity'] == ['ok'],
        'foreign_keys_ok': run['database']['foreign_key_violations'] == 0,
    }


def memory():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize',
                 'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                 'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        values = Counters()
        values.cb = ctypes.sizeof(values)
        handle = ctypes.windll.kernel32.GetCurrentProcess
        handle.restype = wintypes.HANDLE
        query = ctypes.windll.psapi.GetProcessMemoryInfo
        query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        query.restype = wintypes.BOOL
        if query(handle(), ctypes.byref(values), values.cb):
            return {'working_set_bytes': values.WorkingSetSize, 'peak_working_set_bytes': values.PeakWorkingSetSize}
        return {'available': False}
    import resource
    return {'peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}


def _server(pipe, listener, path, port, secret):
    # Process-local configuration; never secret-bearing argv, files or diagnostics.
    os.environ.update(NM_AUTH_MODE='local-development', NM_AUTH_ORIGIN=f'http://127.0.0.1:{port}',
        NM_AUTH_BIND='127.0.0.1', NM_AUTH_DOCS='false', NM_AUTH_WORKERS='1', WEB_CONCURRENCY='1',
        NM_AUTH_TRUSTED_PROXIES='', NM_DATABASE_PATH=str(path),
        NM_AUTH_SECRET=base64.urlsafe_b64encode(secret).decode().rstrip('='))
    logging.disable(logging.CRITICAL)
    from network_monitoring.serve import build_config
    import uvicorn

    async def serve():
        config = build_config(port=port)
        # build_config enforces the production raw-peer contract. Disable console
        # logging only; no application middleware, repository or scheduler replaced.
        config.log_config = None
        app = config.app
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(1500):
                if server.started:
                    break
                if task.done():
                    await task
                    raise RuntimeError('server_startup_failed')
                await asyncio.sleep(.01)
            if not server.started:
                raise RuntimeError('server_startup_deadline')
            rt = app.state.auth_runtime
            assert config.workers == 1 and config.proxy_headers is False and not config.access_log
            assert rt.database_executor.CAPACITY == 32
            assert rt.database_executor._executor._max_workers == 32
            lock = Lock()
            counts = Counter()
            def connected(dbapi, record):
                with lock:
                    counts['native_connections'] += 1
            def error(context):
                code = getattr(context.original_exception, 'sqlite_errorcode', 0) & 255
                with lock:
                    counts['sqlite_busy_locked' if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                           else 'other_sqlalchemy_errors'] += 1
            event.listen(rt.engine, 'connect', connected)
            event.listen(rt.engine, 'handle_error', error)
            def snapshot():
                with lock:
                    result = dict(counts)
                names = Counter('db' if t.name.startswith('nm-auth-db') else
                                'hash' if t.name.startswith('nm-argon2') else 'other'
                                for t in threads())
                result.update(threads=dict(names), db_reservations=rt.database_executor._active,
                              db_capacity=rt.database_executor.CAPACITY, db_worker_limit=32,
                              cpu_s=time.process_time(), memory=memory(),
                              hash_reservations=rt.executor._active, pool=type(rt.engine.pool).__name__)
                return result
            pipe.send({'ready': True, 'state': snapshot()})
            while True:
                action = await asyncio.to_thread(pipe.recv)
                if action == 'reset':
                    with lock:
                        counts.clear()
                    pipe.send(snapshot())
                elif action == 'snapshot':
                    pipe.send(snapshot())
                elif action == 'stop':
                    server.should_exit = True
                    await task
                    pipe.send({'stopped': True, 'db_reservations': rt.database_executor._active,
                               'db_closed': rt.database_executor._closed, 'hash_closed': rt.executor._closed})
                    return
                else:
                    raise RuntimeError('invalid_control_action')
        finally:
            server.should_exit = True
            if not task.done():
                await task
    try:
        asyncio.run(serve())
    except BaseException:
        try:
            pipe.send({'error': 'server_failed'})
        except (OSError, EOFError):
            pass
        raise SystemExit(1) from None
    finally:
        pipe.close()
        listener.close()


def control(pipe, action, timeout=15):
    pipe.send(action)
    if not pipe.poll(timeout):
        raise RuntimeError('server_control_deadline')
    result = pipe.recv()
    if 'error' in result:
        raise RuntimeError('server_control_failed')
    return result


def states(engine, digests):
    with engine.connect() as c:
        values = []
        for i, digest in enumerate(digests):
            row = c.execute(select(m.auth_sessions.c.user_id, m.auth_sessions.c.created_at_us,
                m.auth_sessions.c.last_seen_at_us, m.auth_sessions.c.absolute_expires_at_us,
                m.auth_sessions.c.revoked_at_us).where(m.auth_sessions.c.token_digest == digest)).mappings().one()
            values.append({'session_index': i, **dict(row)})
        return values


def database_checks(engine, before, digests):
    after = states(engine, digests)
    immutable = ('session_index', 'user_id', 'created_at_us', 'absolute_expires_at_us', 'revoked_at_us')
    valid = all(all(a[k] == b[k] for k in immutable) and a['revoked_at_us'] is None
                and a['created_at_us'] <= b['last_seen_at_us'] <= a['last_seen_at_us'] < a['absolute_expires_at_us']
                for b, a in zip(before, after))
    with engine.connect() as c:
        counts = {name: c.scalar(select(func.count()).select_from(table)) for name, table in
                  (('sessions', m.auth_sessions), ('users', m.users), ('roles', m.roles))}
        return dict(before=before, after=after, counts=counts,
            invariants_ok=valid and counts == {'sessions': len(digests), 'users': 2, 'roles': 2},
            integrity=c.exec_driver_sql('PRAGMA integrity_check').scalars().all(),
            foreign_key_violations=len(c.exec_driver_sql('PRAGMA foreign_key_check').all()),
            pragmas={p: c.exec_driver_sql('PRAGMA '+p).scalar_one() for p in
                     ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')})


def fixture(path, count):
    cfg = Config(str(ROOT/'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, '0002')
    engine = create_sqlite_engine(path, require_existing=True)
    # Authorized isolated acceptance fixtures only. All credentials and valid P1
    # encoded hashes remain transient except the required disposable users column.
    password = secrets.token_urlsafe(24)
    encoded = Argon2Passwords().hash(password)
    with engine.begin() as c:
        c.execute(m.roles.insert(), [{'id': 1, 'name': 'Administrator'}, {'id': 2, 'name': 'Viewer'}])
        c.execute(m.users.insert(), [dict(id=i, username=f'fixture-{i}', password_hash=encoded,
                   role_id=i, enabled=True) for i in (1, 2)])
    tokens, digests, identities = [], [], []
    now = time.time_ns()//1000
    repository = SessionRepository(engine)
    for i in range(count):
        raw = secrets.token_bytes(32)
        token = base64.urlsafe_b64encode(raw).decode().rstrip('=')
        digest = hashlib.sha256(raw).hexdigest()
        user_id = i % 2 + 1
        assert repository.insert(digest, user_id, encoded, now)
        tokens.append(token)
        digests.append(digest)
        identities.append(dict(id=user_id, username=f'fixture-{user_id}', role='Administrator' if user_id == 1 else 'Viewer'))
    return engine, tokens, digests, identities


def client():
    return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(retries=0, http1=True, http2=False,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1)),
        timeout=httpx.Timeout(REQUEST_DEADLINE), follow_redirects=False, trust_env=False)


async def request(client, url, token, identity):
    started = time.perf_counter()
    status, category, valid, port, protocol = None, None, False, None, False
    try:
        async with asyncio.timeout(REQUEST_DEADLINE):
            response = await client.get(url+'/auth/me', headers={'Cookie': 'nm_session='+token})
            # get() consumes the complete response body before returning.
            status = response.status_code
            protocol = response.http_version == 'HTTP/1.1'
            stream = response.extensions.get('network_stream')
            if stream:
                address = stream.get_extra_info('client_addr')
                if address:
                    port = address[1]
            if status == 200:
                valid = response.json() == identity
                if not valid:
                    category = 'incorrect_identity'
            elif status == 503:
                category = 'generic_503' if response.content == b'{"detail":"service_unavailable"}' else 'unsafe_503'
            else:
                category = 'unexpected_http_status'
            if not protocol:
                category = 'unexpected_http_protocol'
    except (TimeoutError, httpx.TimeoutException):
        category = 'request_deadline'
    except Exception:
        category = 'client_transport_or_body_error'
    return [(time.perf_counter()-started)*1000, status, category, valid, protocol, port]


async def load(clients, url, tokens, identities, concurrency):
    barrier = asyncio.Barrier(concurrency+1)
    release = asyncio.Event()
    records = []
    attempted = 0
    async def worker(i):
        nonlocal attempted
        await barrier.wait()
        await release.wait()
        for n in range(REQUESTS//concurrency):
            attempted += 1
            result = await request(clients[i], url, tokens[i % len(tokens)], identities[i % len(identities)])
            records.append([i, n, *result])
    tasks = [asyncio.create_task(worker(i)) for i in range(concurrency)]
    await barrier.wait()
    start = time.perf_counter()
    release.set()
    deadline = False
    try:
        async with asyncio.timeout(RUN_DEADLINE):
            await asyncio.gather(*tasks)
    except TimeoutError:
        deadline = True
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    duration = time.perf_counter()-start
    errors = Counter(r[4] for r in records if r[4])
    statuses = Counter(str(r[3]) for r in records if r[3] is not None)
    return dict(attempted=attempted, completed=len(records), responses_completed=sum(statuses.values()),
        successful=sum(r[3] == 200 and r[5] for r in records), statuses=dict(statuses), errors=dict(errors),
        timeouts=errors['request_deadline'], unfinished=attempted-len(records),
        requests_not_started=REQUESTS-attempted, run_deadline=deadline, duration_s=duration,
        completed_requests_per_second=len(records)/duration,
        successful_requests_per_second=sum(r[3] == 200 and r[5] for r in records)/duration,
        overall=percentiles([r[2] for r in records]),
        successful_only=percentiles([r[2] for r in records if r[3] == 200 and r[5]]),
        client_connection_counts={str(i): len({r[7] for r in records if r[0] == i and r[7] is not None}) for i in range(concurrency)},
        record_columns=['client', 'sequence', 'latency_ms', 'status', 'error', 'identity_correct', 'http_1_1', 'local_port'],
        records=records)


async def experiment(profile, concurrency, repetition, *, forced_lock=False):
    result = dict(profile=profile, concurrency=concurrency, repetition=repetition,
                  started_utc=datetime.now(timezone.utc).isoformat(), forced_lock=forced_lock)
    engine = process = listener = parent = child = None
    with tempfile.TemporaryDirectory(prefix='nm-p6-http-') as directory:
        try:
            engine, tokens, digests, identities = fixture(Path(directory)/'fixture.sqlite',
                                                          1 if profile == 'A' else concurrency)
            listener = socket.socket()
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
            context = mp.get_context('spawn')
            parent, child = context.Pipe()
            process = context.Process(target=_server, args=(child, listener, Path(directory)/'fixture.sqlite', port, secrets.token_bytes(32)))
            process.start()
            child.close()
            child = None
            listener.close()
            listener = None
            if not await asyncio.to_thread(parent.poll, 20):
                raise RuntimeError('server_ready_deadline')
            ready = parent.recv()
            assert ready.get('ready') is True
            result['server_ready'] = ready['state']
            url = f'http://127.0.0.1:{port}'
            clients = [client() for _ in range(concurrency)]
            try:
                for n in range(WARMUP):
                    i = n % concurrency
                    response = await request(clients[i], url, tokens[i % len(tokens)], identities[i % len(identities)])
                    assert response[1] == 200 and response[3] and response[4], 'warmup_failed'
                # Forward-only activity reset through P2; immutable fields and
                # trigger unchanged. No backward timestamp edits or reinsertion.
                reset_at = time.time_ns()//1000
                repo = SessionRepository(engine)
                for digest in digests:
                    assert repo.touch(digest, reset_at, allowed_roles={'Administrator', 'Viewer'}) is not None
                before = states(engine, digests)
                result['warmup_successes'] = WARMUP
                result['activity_reset'] = 'forward-only P2 touch at one UTC instant after warmup'
                result['server_before'] = await asyncio.to_thread(control, parent, 'reset')
                if forced_lock:
                    with engine.connect().execution_options(sqlite_begin_immediate=True) as held:
                        with held.begin():
                            first = await request(clients[0], url, tokens[0], identities[0])
                    recovery = await request(clients[0], url, tokens[0], identities[0])
                    result.update(forced_response={'latency_ms': first[0], 'status': first[1], 'category': first[2]},
                        recovery_response={'latency_ms': recovery[0], 'status': recovery[1], 'identity_correct': recovery[3]},
                        activity_before_lock=before, activity_after_recovery=states(engine, digests))
                else:
                    result.update(await load(clients, url, tokens, identities, concurrency))
                result['server_after'] = await asyncio.to_thread(control, parent, 'snapshot')
            finally:
                for connection in clients:
                    await connection.aclose()
            result['shutdown'] = await asyncio.to_thread(control, parent, 'stop')
            process.join(timeout=15)
            assert process.exitcode == 0 and result['shutdown']['db_reservations'] == 0
            result['database'] = database_checks(engine, before, digests)
            assert list(result['database']['pragmas'].values()) == ['delete', 2, 1, 5000]
            if forced_lock:
                result['passed'] = (result['forced_response']['status'] == 503 and
                    result['forced_response']['category'] == 'generic_503' and 4500 <= first[0] < 6000 and
                    recovery[1] == 200 and recovery[3] and result['database']['invariants_ok'] and
                    result['database']['integrity'] == ['ok'] and not result['database']['foreign_key_violations'] and
                    result['server_after'].get('sqlite_busy_locked', 0) == 1)
            else:
                result['busy_503'] = result['server_after'].get('sqlite_busy_locked', 0)
                generic = result['errors'].get('generic_503', 0)
                other = sum(v for key, v in result['errors'].items() if key != 'generic_503')
                result['unexpected_failures'] = other + abs(generic-result['busy_503']) + result['server_after'].get('other_sqlalchemy_errors', 0)
                result['gates'] = gates(result)
                result['passed'] = all(result['gates'].values())
        except Exception:
            # Never serialize exception text/locals, which may contain credentials.
            result.update(passed=False, harness_error='experiment_setup_execution_or_cleanup_failed')
        finally:
            if process is not None and process.is_alive():
                try:
                    await asyncio.to_thread(control, parent, 'stop')
                    process.join(timeout=15)
                except Exception:
                    pass
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=10)
                    result['abnormal_server_termination'] = True
            if engine is not None:
                engine.dispose()
            for handle in (parent, child, listener):
                if handle is not None:
                    handle.close()
    result['fixture_disposed'] = True
    return result


def environment():
    info = dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version, platform=platform.platform(),
                cpu_logical=os.cpu_count(), load_driver={'package': 'httpx2', 'version': version('httpx2'),
                'http1': True, 'http2': False, 'retries': 0, 'follow_redirects': False, 'trust_env': False,
                'connections_per_client': 1, 'request_deadline_s': 6, 'run_deadline_s': 120},
                versions={name: version(name) for name in ('uvicorn', 'httpcore2', 'anyio', 'h11', 'SQLAlchemy', 'alembic', 'argon2-cffi')},
                temp_filesystem='local platform temporary directory; disposable SQLite file per run')
    if os.name == 'nt':
        query = "@{cpu=@(Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors);ram_bytes=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory;disks=@(Get-PhysicalDisk | Select-Object FriendlyName,MediaType,BusType,Size)} | ConvertTo-Json -Depth 4 -Compress"
        data = subprocess.run(['powershell', '-NoProfile', '-Command', query], capture_output=True, timeout=20)
        try:
            info['hardware'] = json.loads(data.stdout.decode('utf-8-sig'))
        except (ValueError, UnicodeError):
            info['hardware'] = {'available': False}
    else:
        info['hardware'] = {'cpu': [line.strip() for line in Path('/proc/cpuinfo').read_text().splitlines() if line.startswith('model name')][:1],
             'memory': [line for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith(('MemTotal:', 'MemAvailable:', 'SwapTotal:'))],
             'storage': [{'device': p.name, 'rotational': (p/'queue/rotational').read_text().strip(),
                          'model': (p/'device/model').read_text().strip() if (p/'device/model').exists() else 'not exposed'}
                         for p in Path('/sys/block').iterdir() if (p/'queue/rotational').exists() and not p.name.startswith(('loop', 'ram'))]}
    return info


async def matrix(output, manifest, *, matrix_only=False):
    assert not output.exists(), 'Use a new output path; never overwrite a run'
    source = json.loads(manifest.read_text(encoding='utf-8'))
    def unchanged():
        return all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest() == h for p, h in source.items())
    assert unchanged()
    report = dict(phase='T08-P6 Phase A', environment=environment(), source_manifest=source,
        configuration=dict(requests=REQUESTS, warmup=WARMUP, concurrencies=CONCURRENCIES, repetitions=REPETITIONS,
                           workers=1, database_workers=32, maximum_admitted_db_jobs=32, profile_order=['A', 'B']),
        runs=[], acceptance='incomplete', forced_lock=None)
    def save():
        output.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    for profile in ('A', 'B'):
        for concurrency in CONCURRENCIES:
            for repetition in range(1, REPETITIONS+1):
                result = await experiment(profile, concurrency, repetition)
                report['runs'].append(result)
                report['source_unchanged'] = unchanged()
                assert report['source_unchanged']
                if not result['passed']:
                    report['acceptance'] = 'STOPPED: first failed run; design review required'
                    save()
                    print(f"STOP {profile}/{concurrency}/{repetition}: " + json.dumps(result.get('gates', {'harness_error': result.get('harness_error')})), flush=True)
                    return 1
                save()
                print(f"PASS {profile}/{concurrency}/{repetition}: p95={result['overall']['p95_ms']:.3f} p99={result['overall']['p99_ms']:.3f} busy={result['busy_503']}", flush=True)
    if matrix_only:
        report['acceptance'] = 'Normal-load matrix passed; separate forced-lock experiment pending'
        save()
        return 0
    report['forced_lock'] = await experiment('A', 1, 1, forced_lock=True)
    report['acceptance'] = 'Phase A matrix/lock passed; not full T08 acceptance' if report['forced_lock']['passed'] else 'STOPPED: forced-lock gate failed; design review required'
    report['source_unchanged'] = unchanged()
    assert report['source_unchanged']
    save()
    return 0 if report['forced_lock']['passed'] else 1


if __name__ == '__main__':
    mp.freeze_support()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source-manifest', type=Path, required=True)
    parser.add_argument('--matrix-only', action='store_true', help='Defer forced-lock until both platform matrices pass')
    args = parser.parse_args()
    raise SystemExit(asyncio.run(matrix(args.output.resolve(), args.source_manifest.resolve(), matrix_only=args.matrix_only)))
