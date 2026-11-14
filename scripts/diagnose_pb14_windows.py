"""120s narrow observational replay; application source and thresholds unchanged."""
import asyncio, json, multiprocessing as mp, os, shutil, sys, threading, time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'.venv-pb14-campaign')]
import campaign as h
ORIGINAL_SERVER=h.server_process

def install(folder):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from network_monitoring.infrastructure.persistence.database import _WriterConnection
    import network_monitoring.infrastructure.persistence.telemetry_reads as reads
    from network_monitoring.infrastructure.persistence.snmp_reads import SnmpReadRepository
    from network_monitoring.infrastructure.persistence.syslog_reads import SyslogReadRepository
    from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
    log=open(Path(folder)/'stages.jsonl','a',buffering=1)
    def record(stage,wall,cpu,**extra):
        trace=h.TRACE.get()
        log.write(json.dumps(dict(id=None if trace is None else trace['id'],stage=stage,wall_ms=(time.perf_counter()-wall)*1000,cpu_ms=(time.thread_time()-cpu)*1000,thread=threading.get_native_id(),end_monotonic=time.monotonic(),**extra))+'\n')
    def wrap(owner,name,label):
        original=getattr(owner,name)
        def timed(*args,**kwargs):
            w=time.perf_counter(); c=time.thread_time()
            try:return original(*args,**kwargs)
            finally:record(label,w,c)
        setattr(owner,name,timed)
    wrap(Engine,'connect','connection_setup_including_pragmas')
    wrap(reads,'authorize_session','snapshot_authorization')
    wrap(_WriterConnection,'_admit_writer','writer_admission')
    original_run=DatabaseExecutor.run
    async def measured_run(self,operation,/,*args,**kwargs):
        submitted=time.perf_counter()
        def entered():
            trace=h.TRACE.get()
            log.write(json.dumps(dict(id=None if trace is None else trace['id'],stage='executor_queue',wall_ms=(time.perf_counter()-submitted)*1000,cpu_ms=None,thread=threading.get_native_id(),end_monotonic=time.monotonic()))+'\n')
            return operation(*args,**kwargs)
        return await original_run(self,entered)
    DatabaseExecutor.run=measured_run
    for method in ('commit','rollback','close'):
        wrap(_WriterConnection,method,'native_'+method)
    @event.listens_for(Engine,'before_cursor_execute')
    def before(c,cur,sql,params,context,many):
        context._diagnostic_start=(time.perf_counter(),time.thread_time())
        # SQL text only; no session hashes, raw messages or parameters.
        context._diagnostic_kind=('revision' if 'alembic_version' in sql else 'business' if any(t in sql for t in ('syslog_messages','network_interfaces','interface_metrics','snmp_collections')) else 'authorization' if any(t in sql for t in ('users','sessions')) else 'transaction')
    @event.listens_for(Engine,'after_cursor_execute')
    def after(c,cur,sql,params,context,many):
        record('sql_'+context._diagnostic_kind,*context._diagnostic_start,sql_verb=sql.split()[0])
    for cls in (SnmpReadRepository,SyslogReadRepository):
        original=cls.retrieve
        def timed(self,*args,_original=original,**kwargs):
            w=time.perf_counter(); cpu=time.thread_time(); marks=[]
            def trace(frame,action,arg):
                if frame.f_code.co_name=='snapshot' and frame.f_code.co_filename.replace('\\','/').endswith('/persistence/telemetry_reads.py'):
                    if action=='line': marks.append(dict(line=frame.f_lineno,wall_ms=(time.perf_counter()-w)*1000,cpu_ms=(time.thread_time()-cpu)*1000))
                    return trace
                return None
            previous=sys.gettrace(); sys.settrace(trace)
            try:return _original(self,*args,**kwargs)
            finally:
                sys.settrace(previous); record('native_total',w,cpu,snapshot_marks=marks)
        cls.retrieve=timed

def server(pipe,db,folder,ingestion):
    install(folder)
    ORIGINAL_SERVER(pipe,db,folder,ingestion)

async def main():
    out=ROOT/'.venv-p2-diagnostics'/os.environ.get('PB14_DIAGNOSTIC_LABEL','windows-targeted'); out.mkdir(exist_ok=False)
    h.verify_source()
    source=h.OUT/'seed.sqlite'; db=out/'work.sqlite'
    shutil.copyfile(source,db)
    h.server_process=server
    # Preserve original function before replacing module entry point.
    srv=h.Server(db,out,True)
    rows=[]; stats={}; stop=asyncio.Event()
    try:
        async with h.httpx.AsyncClient(base_url=srv.origin,timeout=30) as client:
            await h.authenticate(client,srv.origin)
            producer=asyncio.create_task(h.udp_producer(srv.info['udp_port'],stop,stats))
            meta=json.loads((h.OUT/'seed.json').read_text())
            # Existing mixed route order and 5 requests/s, two clients, 120s only.
            load=await h.paced(client,meta,int(os.environ.get('PB14_DIAGNOSTIC_SECONDS','120')),'diagnostic',rows)
            # Replay exact paths implicated in original evidence.
            for i in range(20):
                url='/devices/42/snmp/interfaces' if i%2==0 else f'/syslog-events?from_us={meta["anchor_us"]-h.DAY}&to_us={meta["anchor_us"]}&association=unlinked&limit=100'
                await h.request(client,url,f'exact-{i}','target','target',rows)
            stop.set(); await producer
    finally:
        shutdown=await asyncio.to_thread(srv.stop)
        h.dump(out/'client.json',rows)
        h.dump(out/'result.json',dict(load=load,producer=stats,shutdown=shutdown,definition='Diagnostic only: tracing adds overhead; 120s mix plus 20 exact-path requests, no acceptance inference.'))
    h.verify_source()

if __name__=='__main__':
    mp.freeze_support(); asyncio.run(main())
