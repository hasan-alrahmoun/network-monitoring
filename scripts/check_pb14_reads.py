"""Private PB-14 volume diagnostic over real loopback HTTP, never production.

Creates a new disposable revision-0006 database; no WAL or policy changes.
This bounded diagnostic is an acceptance gate, not the 3x30-minute campaign.
If a legal scenario fails, preserve its timings and plans for review rather
than silently changing limits/indexes or running a misleading nominal campaign.
"""
import argparse
import asyncio
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import socket
import sqlite3
from threading import Thread, Lock
import time

from alembic import command
from alembic.config import Config
import httpx2 as httpx
import uvicorn
from sqlalchemy import event

from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.security.passwords import Argon2Passwords
from network_monitoring.infrastructure.security.config import SecuritySettings
from network_monitoring.infrastructure.syslog_runtime import SyslogSettings
from network_monitoring.main import create_app, RAW_PEER_CONTRACT
from network_monitoring.serve import RawPeerConfig


PASSWORD = 'PB14 disposable measurement only'
DAY = 86400000000


def seed(path, count):
    root=Path(__file__).resolve().parents[1]
    cfg=Config(str(root/'alembic.ini')); cfg.attributes['database_path']=path
    command.upgrade(cfg,'head')
    now=time.time_ns()//1000
    engine=create_sqlite_engine(path)
    encoded=Argon2Passwords().hash(PASSWORD)
    with engine.begin() as c:
        c.execute(m.roles.insert().values(id=1,name='Administrator'))
        c.execute(m.users.insert().values(id=1,username='measure',password_hash=encoded,role_id=1))
        c.execute(m.devices.insert(),[dict(id=i,name=f'Synthetic device {i}',ipv4_address=0x7f000000+i) for i in range(1,101)])
        c.execute(m.configurations.insert(),[dict(device_id=i,icmp_enabled=False,snmp_enabled=False,
            icmp_interval_seconds=30,snmp_interval_seconds=60) for i in range(1,101)])
    # Chunked DELETE/FULL commits; the schema's existing indexes are retained.
    with engine.begin() as c:
        for start in range(0,count,5000):
            rows=[]
            for i in range(start,min(start+5000,count)):
                recent=i >= count-100000
                t=now-DAY+(i-(count-100000))*DAY//100000 if recent else now-7*DAY+i*5*DAY//max(1,count-100000)
                rows.append(dict(id=i+1,received_at=t,device_id=None if i%5==0 else i%100+1,
                    source_address=f'192.0.2.{i%100+1}',raw_message='synthetic event '+str(i),
                    message='stored synthetic text',hostname='fixture',raw_bytes=b'synthetic fixture',
                    parse_status='UNKNOWN' if i%10==0 else 'FAILED' if i%10==1 else 'SUCCESS',
                    severity=None if i%10==0 else i%8,facility=i%24))
            c.execute(m.syslog_messages.insert(),rows)
    # Populated identity/latest/join paths. Full 60-second seven-day SNMP
    # volume is deliberately a separate campaign, not claimed by this gate.
    with engine.begin() as c:
        c.execute(m.snmp_collections.insert(),[dict(id=i,device_id=1,collected_at=now-20000+i,
            outcome='SUCCESS' if i==1 else 'REQUEST_TIMEOUT',uptime_ticks=None) for i in range(1,10002)])
        interfaces=[]; next_id=1
        for device in range(1,101):
            for index in range(1,(256 if device<=10 else 16)+1):
                interfaces.append(dict(id=next_id,device_id=device,if_index=index,description='Synthetic interface'))
                next_id+=1
        c.execute(m.interfaces.insert(),interfaces)
        c.execute(m.metrics.insert(),[dict(id=i,device_id=1,interface_id=i,collection_id=1,
            collected_at=now-19999,administrative_status=(i%3)+1,operational_status=1,
            in_octets='18446744073709551615',out_octets='0') for i in range(1,257)])
    engine.dispose()
    return now


def percentile(values, p): return sorted(values)[max(0,math.ceil(len(values)*p)-1)] if values else None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',required=True)
    parser.add_argument('--events',type=int,default=1000000)
    parser.add_argument('--requests',type=int,default=100)
    parser.add_argument('--reuse-disposable',action='store_true')
    args=parser.parse_args()
    directory=Path(args.directory).resolve(); directory.mkdir(parents=True,exist_ok=True)
    path=directory/'measurement.sqlite'
    started=time.monotonic()
    if path.exists():
        if not args.reuse_disposable: raise SystemExit('Refusing to overwrite measurement database')
        with closing(sqlite3.connect(path)) as c:
            if c.execute('SELECT count(*) FROM syslog_messages').fetchone()[0]!=args.events:
                raise SystemExit('Disposable dataset size mismatch')
            now=c.execute('SELECT max(received_at) FROM syslog_messages').fetchone()[0]+DAY//100000
    else: now=seed(path,args.events)
    print('seeded disposable dataset',flush=True)
    listener=socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(2048)
    port=listener.getsockname()[1]; origin=f'http://127.0.0.1:{port}'
    settings=SecuritySettings('local-development',origin,'127.0.0.1',(),False,bytes(range(32)))
    app=create_app(settings=settings,database_path=path,transport_contract=RAW_PEER_CONTRACT)
    config=RawPeerConfig(app,host='127.0.0.1',port=port,workers=1,proxy_headers=False,
                         access_log=False,log_config=None,log_level='critical')
    server=uvicorn.Server(config)
    thread=Thread(target=lambda:asyncio.run(server.serve(sockets=[listener])),daemon=True)
    thread.start()
    for _ in range(2000):
        if server.started: break
        if not thread.is_alive(): raise RuntimeError('measurement_server_failed')
        time.sleep(.01)
    if not server.started: raise RuntimeError('measurement_startup_timeout')
    rt=app.state.auth_runtime
    native=[]; lock=Lock(); sql={}
    for store in (rt.telemetry_reads.snmp,rt.telemetry_reads.syslog):
        original=store.retrieve
        def timed(*args,_original=original,**kwargs):
            start=time.monotonic()
            try: return _original(*args,**kwargs)
            finally:
                with lock: native.append((time.monotonic()-start)*1000)
        store.retrieve=timed
    def observe(c,cu,statement,parameters,*unused):
        if statement.startswith('SELECT') and ('syslog_messages' in statement or 'snmp_collections' in statement):
            with lock: sql[(statement,str(parameters))]=(statement,parameters)
    event.listen(rt.engine,'before_cursor_execute',observe)
    result=dict(platform=platform.platform(),python=platform.python_version(),sqlite=sqlite3.sqlite_version,
        profile='diagnostic gate, not full acceptance',events=args.events,recent_events=min(args.events,100000),
        devices=100,interfaces=4000,snmp_collections=10001,metric_samples=256,
        source_manifest={str(p):hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in ('src','tests','migrations') for p in Path(folder).rglob('*.py')},scenarios=[])
    try:
        with httpx.Client(base_url=origin,timeout=10,trust_env=False) as client:
            proof=re.search(r'data-csrf="([A-Za-z0-9_-]+)"',client.get('/auth/login').text).group(1)
            logged=client.post('/auth/login',json=dict(username='measure',password=PASSWORD),
                headers={'Origin':origin,'X-CSRF-Token':proof})
            assert logged.status_code==200
            root='/devices/1/snmp'; window=f'from_us={now-DAY}&to_us={now}'
            scenarios=[('snmp-summary',root),('snmp-inventory',root+'/interfaces'),
                ('snmp-interface',root+'/interfaces/1'),
                ('snmp-history',root+'/interfaces/1/history?'+window),
                ('snmp-collections',root+'/collections?'+window),
                ('syslog-list','/syslog-events?'+window+'&limit=100'),
                ('syslog-detail',f'/syslog-events/{args.events}'),
                ('syslog-zero-source','/syslog-events?'+window+'&source_address=203.0.113.250'),
                ('syslog-sparse','/syslog-events?'+window+'&source_address=192.0.2.2&severity=1&limit=100'),
                ('syslog-unlinked','/syslog-events?'+window+'&association=unlinked&limit=100')]
            for name,url in scenarios:
                elapsed=[]; statuses={}; sizes=[]; native.clear()
                # Warm request is excluded explicitly.
                client.get(url); native.clear()
                for _ in range(args.requests):
                    start=time.monotonic(); response=client.get(url)
                    elapsed.append((time.monotonic()-start)*1000)
                    statuses[str(response.status_code)]=statuses.get(str(response.status_code),0)+1
                    sizes.append(len(response.content))
                entry=dict(name=name,url=url,requests=args.requests,statuses=statuses,
                    http_p95_ms=percentile(elapsed,.95),native_p95_ms=percentile(native,.95),
                    max_response_bytes=max(sizes),rate_503=statuses.get('503',0)/args.requests)
                result['scenarios'].append(entry)
                print(json.dumps(entry),flush=True)
            # Capture plans after measurement, no SQL instrumentation in response.
            with rt.engine.connect() as c:
                result['query_plans']=[dict(sql=statement,parameters=list(parameters),
                    plan=[list(row) for row in c.exec_driver_sql('EXPLAIN QUERY PLAN '+statement,parameters)])
                    for statement,parameters in list(sql.values())]
            # Concurrent phase is separate from sequential scenario statistics.
            def request_once(_):
                start=time.monotonic(); response=client.get(root+'/interfaces')
                return response.status_code,(time.monotonic()-start)*1000
            with ThreadPoolExecutor(max_workers=4) as pool: concurrent=list(pool.map(request_once,range(100)))
            result['four_concurrent']=dict(requests=100,statuses={str(code):sum(s==code for s,t in concurrent)
                for code in set(s for s,t in concurrent)},http_p95_ms=percentile([t for s,t in concurrent],.95))
    finally:
        event.remove(rt.engine,'before_cursor_execute',observe)
        server.should_exit=True; thread.join(15); listener.close()
        result['shutdown_complete']=not thread.is_alive()
        result['elapsed_seconds']=time.monotonic()-started
        with closing(sqlite3.connect(path)) as c:
            result['integrity']=c.execute('PRAGMA integrity_check').fetchone()[0]
            result['foreign_key_violations']=len(c.execute('PRAGMA foreign_key_check').fetchall())
        result['acceptance_blocked']=any(s['rate_503']>.001 or s['http_p95_ms']>500 or
            s['native_p95_ms']>200 or set(s['statuses'])!={'200'} for s in result['scenarios'])
        result['acceptance_blocked'] |= set(result.get('four_concurrent',{}).get('statuses',{}))!={'200'}
        result['pending']=['Arch connectivity','3 x 30-minute acceptance campaign',
            'full seven-day 60-second SNMP metric volume','cold cache and 20 events/s ingestion phase',
            'full-volume max-payload campaign (HTTP/JSON maxima covered by focused tests)']
        (directory/'measurement.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        print('acceptance_blocked='+str(result['acceptance_blocked']),flush=True)


if __name__=='__main__': main()
