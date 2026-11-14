"""Bounded baseline/index comparison on copied full-volume fixtures; no campaigns."""
import argparse, asyncio, hashlib, json, multiprocessing as mp, os, platform, shutil, sqlite3, sys, time
from contextlib import closing
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'.venv-pb14-campaign')]
import campaign as h
from alembic import command
from alembic.config import Config

def digest(db):
    sha=hashlib.sha256()
    for row in db.execute('SELECT * FROM syslog_messages ORDER BY id'):
        sha.update(repr(row).encode())
    return sha.hexdigest()

def probe(dbpath,plans):
    results=[]
    for item in plans:
        # Exact original parameterized business statements, including full projections.
        sql=item['sql']; args=tuple(item['parameters']); samples=[]
        for i in range(3):
            with closing(sqlite3.connect(dbpath)) as c:
                assert c.execute('PRAGMA journal_mode').fetchone()[0]=='delete'
                count=[0]
                def progress():count[0]+=1000;return 0
                c.set_progress_handler(progress,1000)
                w=time.perf_counter();cpu=time.thread_time();rows=c.execute(sql,args).fetchall()
                samples.append(dict(wall_ms=(time.perf_counter()-w)*1000,cpu_ms=(time.thread_time()-cpu)*1000,instructions_floor_1000=count[0]))
                plan=c.execute('EXPLAIN QUERY PLAN '+sql,args).fetchall()
                checksum=hashlib.sha256(repr(rows).encode()).hexdigest()
        cold=None
        if sys.platform!='win32' and '203.0.113.250' in args:
            fd=os.open(dbpath,os.O_RDONLY)
            try:os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
            finally:os.close(fd)
            with closing(sqlite3.connect(dbpath)) as c:
                w=time.perf_counter();cpu=time.thread_time();c.execute(sql,args).fetchall()
                cold=dict(wall_ms=(time.perf_counter()-w)*1000,cpu_ms=(time.thread_time()-cpu)*1000,definition='per-file cache advisory; not proof of OS-cold storage')
        results.append(dict(sql=sql,parameters=list(args),plan=plan,samples=samples,digest=checksum,cache_advice=cold))
    return results

async def main(a):
    a.out.mkdir(parents=True,exist_ok=False)
    meta=json.loads(a.meta.read_text());plans=json.loads(a.plans.read_text())
    result=dict(platform=platform.platform(),sqlite=sqlite3.sqlite_version,seconds_per_variant=a.seconds,variants={})
    for variant in ('baseline','indexed'):
        out=a.out/variant;out.mkdir();db=out/'work.sqlite';shutil.copyfile(a.fixture,db)
        cfg=Config(str(ROOT/'alembic.ini'));cfg.attributes['database_path']=db
        migration={}
        if variant=='indexed':
            with closing(sqlite3.connect(db)) as c:before=digest(c)
            size=db.stat().st_size; w=time.perf_counter();command.upgrade(cfg,'0007')
            migration.update(upgrade_seconds=time.perf_counter()-w,size_before=size,size_after=db.stat().st_size)
            with closing(sqlite3.connect(db)) as c:assert digest(c)==before
            w=time.perf_counter();command.downgrade(cfg,'0006');migration['downgrade_seconds']=time.perf_counter()-w
            migration['size_after_downgrade']=db.stat().st_size
            with closing(sqlite3.connect(db)) as c:
                assert digest(c)==before
                assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='ix_syslog_messages_source_time'").fetchall()
                migration['free_pages_after_downgrade']=c.execute('PRAGMA freelist_count').fetchone()[0]
            w=time.perf_counter();command.upgrade(cfg,'0007');migration['reupgrade_seconds']=time.perf_counter()-w
            with closing(sqlite3.connect(db)) as c:assert digest(c)==before
        measurements=probe(db,plans)
        server=h.Server(db,out,True);records=[];stats={};stop=asyncio.Event()
        try:
            async with h.httpx.AsyncClient(base_url=server.origin,timeout=30) as client:
                await h.authenticate(client,server.origin)
                producer=asyncio.create_task(h.udp_producer(server.info['udp_port'],stop,stats))
                load=await h.paced(client,meta,a.seconds,variant,records)
                stop.set();await producer
        finally:
            shutdown=await asyncio.to_thread(server.stop)
            h.dump(out/'client.json',records)
        with closing(sqlite3.connect(db)) as c:
            integrity=c.execute('PRAGMA integrity_check').fetchone()[0];fk=c.execute('PRAGMA foreign_key_check').fetchall()
            index=c.execute("SELECT sql FROM sqlite_master WHERE name='ix_syslog_messages_source_time'").fetchall()
        traces={r['id']:r for r in map(json.loads,(out/'server.jsonl').read_text().splitlines())}
        final=shutdown['syslog_final']
        entry=dict(migration=migration,queries=measurements,load=load,reads=h.summarize(records,traces),udp=stats,shutdown=shutdown,integrity=integrity,fk=fk,index=index)
        result['variants'][variant]=entry;h.dump(a.out/'results.json',result)
        assert integrity=='ok' and not fk
        assert final['received']==final['committed']==stats['sent'],final
        assert not any(final[k] for k in ('queue_dropped','persistence_failed','shutdown_dropped','size_rejected'))
    before=result['variants']['baseline']['queries'];after=result['variants']['indexed']['queries']
    assert all(x['digest']==y['digest'] for x,y in zip(before,after))
    result['query_results_identical']=True
    h.dump(a.out/'results.json',result)

if __name__=='__main__':
    mp.freeze_support();p=argparse.ArgumentParser();p.add_argument('--fixture',type=Path,required=True);p.add_argument('--meta',type=Path,required=True);p.add_argument('--plans',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--seconds',type=int,default=60)
    asyncio.run(main(p.parse_args()))
