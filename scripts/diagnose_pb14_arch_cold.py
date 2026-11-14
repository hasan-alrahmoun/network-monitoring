"""Read-only full-layout and file-cache-advisory reproductions; no global cache drop."""
import json, os, sqlite3, sys, time
from pathlib import Path

root=Path(sys.argv[1]); out=Path(sys.argv[2])
evidence=json.loads((root/'arch-cold-reproduction.json').read_text())
query=evidence['plans'][0]
files={'original_full_fixture':root/'project/.venv-pb14-campaign/artifacts/seed.sqlite'}
files.update({name:root/f'p2-index-diagnostic-20261114b/{name}.sqlite' for name in ('baseline','source_time','source_time_id','source_severity_time_id')})
result={}
for name,path in files.items():
    rows=[]
    for mode in ('fresh','warm','file_cache_advisory','warm_after_advisory'):
        if mode=='file_cache_advisory':
            fd=os.open(path,os.O_RDONLY)
            try:os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
            finally:os.close(fd)
        c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True); c.execute('PRAGMA query_only=ON')
        count=[0]
        def progress():count[0]+=1000;return 0
        c.set_progress_handler(progress,1000)
        w=time.perf_counter(); cpu=time.thread_time(); values=c.execute(query['sql'],query['parameters']).fetchall()
        rows.append(dict(mode=mode,wall_ms=(time.perf_counter()-w)*1000,cpu_ms=(time.thread_time()-cpu)*1000,instructions_floor_1000=count[0],rows=len(values)))
        c.close()
    result[name]=rows
out.write_text(json.dumps(dict(cache_caveat='DONTNEED is a per-file advisory, not proof of OS-cold storage; all connections fresh; no global cache drop',measurements=result),indent=2))
