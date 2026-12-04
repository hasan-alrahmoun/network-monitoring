"""Run stored telemetry browser checks against a disposable loopback integration fixture."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
import time
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4


scripts = Path(__file__).resolve().parent
source = scripts.parents[1]
large_id = 9007199254740993
playwright = Path(os.environ.get('NM_PLAYWRIGHT_MODULE',
    'C:/Users/ASUS/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))
edge = Path(os.environ.get('NM_BROWSER_EXECUTABLE', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'))


def serve(run, name):
    from alembic import command
    from alembic.config import Config
    from network_monitoring.infrastructure.persistence import models as m
    from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
    from network_monitoring.infrastructure.security.config import SecuritySettings
    from network_monitoring.infrastructure.security.passwords import Argon2Passwords
    from network_monitoring.main import RAW_PEER_CONTRACT, create_app
    from network_monitoring.serve import RawPeerConfig
    import uvicorn

    path = run / 'synthetic.sqlite'
    assert not path.exists()
    config = Config(str(source / 'alembic.ini'))
    config.attributes['database_path'] = path
    command.upgrade(config, 'head')
    now = time.time_ns() // 1000
    engine = create_sqlite_engine(path)
    try:
        password_hash = Argon2Passwords().hash('PB integration synthetic fixture')
        with engine.begin() as c:
            c.execute(m.roles.insert(), [dict(id=1, name='Administrator'), dict(id=2, name='Viewer')])
            c.execute(m.users.insert(), [dict(username=name, role_id=i, password_hash=password_hash)
                                         for i, name in enumerate(('smoke-admin', 'smoke-viewer'), 1)])
            c.execute(m.devices.insert(), [
                dict(id=1, name='Synthetic router', ipv4_address=2130706433, availability_status='UP'),
                dict(id=large_id, name='Empty synthetic router', ipv4_address=2130706434, availability_status='UNKNOWN'),
            ])
            c.execute(m.configurations.insert(), [
                dict(device_id=device_id, icmp_enabled=True, snmp_enabled=False,
                     icmp_interval_seconds=30, snmp_interval_seconds=60)
                for device_id in (1, large_id)
            ])
            c.execute(m.icmp_checks.insert().values(device_id=1, checked_at=now, outcome='SUCCESS', rtt_ms=2.25))
            c.execute(m.interfaces.insert(), [
                dict(id=large_id+i, device_id=1, if_index=i+1,
                     description='<img src=x onerror=alert(1)>' if i == 0 else f'Synthetic interface {i+1}')
                for i in range(26)
            ])
            observed_at = now - 180_000_000
            c.execute(m.snmp_collections.insert(), [
                dict(id=large_id+i, device_id=1, collected_at=observed_at, outcome='SUCCESS', uptime_ticks=4200)
                for i in range(26)
            ])
            c.execute(m.snmp_collections.insert().values(id=large_id+26, device_id=1,
                      collected_at=now-60_000_000, outcome='REQUEST_TIMEOUT'))
            c.execute(m.metrics.insert(), [
                dict(id=large_id+i, device_id=1, collection_id=large_id+i, interface_id=large_id,
                     collected_at=observed_at, administrative_status=2, operational_status=1,
                     in_octets='18446744073709551615', out_octets='0' if i == 0 else None)
                for i in range(26)
            ])
            if name == 'syslog':
                seed_syslog(c, m, now)
            assert c.exec_driver_sql('PRAGMA journal_mode').scalar_one() == 'delete'
    finally:
        engine.dispose()

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        origin = f'http://127.0.0.1:{port}'
        settings = SecuritySettings('local-development', origin, '127.0.0.1', (), False, os.urandom(32))
        app = create_app(settings=settings, database_path=path, transport_contract=RAW_PEER_CONTRACT)
        server = uvicorn.Server(RawPeerConfig(app, host='127.0.0.1', port=port, workers=1,
                                ws='none', proxy_headers=False, access_log=False))

        def stop():
            sys.stdin.readline()
            server.should_exit = True

        Thread(target=stop, daemon=True).start()
        (run / 'origin.txt').write_text(origin)
        server.run(sockets=[listener])


def seed_syslog(c, models, now):
    retired = large_id + 50
    c.execute(models.devices.insert().values(id=retired, name='Retired synthetic router',
              ipv4_address=2130706433, deleted_at=now-600_000_000))
    receipt = now-300_000_000
    c.execute(models.syslog_messages.insert(), [
        dict(id=large_id+i, received_at=receipt, device_id=1, source_address='192.0.2.6',
             raw_message=f'Raw fixture event {i}', message=f'Fixture event {i}', severity=6, parse_status='SUCCESS')
        for i in range(24)
    ])
    c.execute(models.syslog_messages.insert().values(id=large_id+24, received_at=receipt, device_id=retired,
              source_address='127.0.0.1', raw_message='Historical message', message='Historical message',
              hostname='retired-router', severity=4, facility=1, parse_status='SUCCESS'))
    c.execute(models.syslog_messages.insert().values(id=large_id+25, received_at=receipt,
              source_address='198.51.100.7', raw_message='Failed synthetic parse', parse_status='FAILED'))
    hostile = '<img src=x onerror=alert(1)>'
    c.execute(models.syslog_messages.insert().values(id=large_id+26, received_at=receipt, device_id=1,
              source_address='127.0.0.1', raw_message=hostile+' R'*5000, message=hostile+' P'*150,
              hostname='fixture-router', severity=0, facility=0, parse_status='SUCCESS', raw_bytes=b'\xff\x00'))
    c.execute(models.syslog_messages.insert().values(id=large_id+27, received_at=now-10_800_000_000,
              source_address='192.0.2.8', raw_message='Older fixture event', parse_status='UNKNOWN'))


def check(name='snmp'):
    assert playwright.joinpath('package.json').is_file() and edge.is_file()
    assert name in {'snmp', 'syslog'}
    evidence = source / f'.venv-{name}-ui-check'
    evidence.mkdir(exist_ok=True)
    run = evidence / ('browser-' + uuid4().hex[:8])
    run.mkdir()
    env = {**os.environ, 'PYTHONPATH': str(source / 'src'), 'PYTHONDONTWRITEBYTECODE': '1',
           'TMPDIR': str(run), 'TEMP': str(run), 'TMP': str(run)}
    with (run / 'server.log').open('w') as log:
        server = subprocess.Popen([sys.executable, '-B', '-W', 'error', __file__, 'serve', str(run), name],
                                  cwd=source, env=env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                if server.poll() is not None:
                    raise RuntimeError('Synthetic fixture exited during startup')
                if (run / 'origin.txt').is_file():
                    origin = (run / 'origin.txt').read_text()
                    try:
                        with urlopen(origin + '/health', timeout=.5) as response:
                            if response.status == 200:
                                break
                    except (URLError, OSError):
                        pass
                time.sleep(.25)
            else:
                raise RuntimeError('Synthetic fixture did not become ready')
            with (run / 'smoke.log').open('w') as output:
                result = subprocess.run(['node', str(scripts / f'{name}_smoke.cjs'), str(playwright), str(edge),
                                         origin, str(run / 'checks.json')], env=env, cwd=source,
                                        stdout=output, stderr=subprocess.STDOUT, timeout=60)
            if result.returncode:
                print((run / 'smoke.log').read_text(encoding='utf-8', errors='replace'), file=sys.stderr)
                result.check_returncode()
        finally:
            if server.poll() is None:
                try:
                    server.stdin.write(b'stop\n')
                    server.stdin.flush()
                    server.wait(timeout=15)
                except (BrokenPipeError, subprocess.TimeoutExpired):
                    server.terminate()
                    server.wait(timeout=10)
            server.stdin.close()
        assert server.returncode == 0
    print(json.dumps({'run': str(run), 'checks': json.loads((run / 'checks.json').read_text(encoding='utf-8'))}))


if len(sys.argv) > 1 and sys.argv[1] == 'serve':
    serve(Path(sys.argv[2]), sys.argv[3])
else:
    check(sys.argv[1] if len(sys.argv) > 1 else 'snmp')
