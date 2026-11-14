"""Disposable Syslog-only index experiment; source opened read-only."""
import argparse, hashlib, json, platform, sqlite3, time
from pathlib import Path

def run(source, evidence, out):
    out.mkdir(parents=True, exist_ok=False)
    plans=json.loads(evidence.read_text())['plans']
    result={'platform':platform.platform(),'sqlite':sqlite3.sqlite_version,'cold_definition':'fresh SQLite connection; OS cache uncontrolled; copy warms OS cache','variants':{}}
    variants={'baseline':None,'source_time':'source_address, received_at','source_time_id':'source_address, received_at, id','source_severity_time_id':'source_address, severity, received_at, id'}
    for name, columns in variants.items():
        path=out/(name+'.sqlite')
        c=sqlite3.connect(path, uri=True)
        c.execute('ATTACH DATABASE ? AS original',(source.resolve().as_uri()+'?mode=ro',))
        for table in ('devices','syslog_messages'):
            ddl=c.execute('SELECT sql FROM original.sqlite_master WHERE type="table" AND name=?',(table,)).fetchone()[0]
            c.execute(ddl)
            c.execute(f'INSERT INTO {table} SELECT * FROM original.{table}')
        for (ddl,) in c.execute("SELECT sql FROM original.sqlite_master WHERE type='index' AND tbl_name IN ('devices','syslog_messages') AND sql IS NOT NULL").fetchall(): c.execute(ddl)
        c.commit(); c.execute('DETACH DATABASE original')
        before=path.stat().st_size; started=time.perf_counter()
        if columns: c.execute('CREATE INDEX diagnostic_candidate ON syslog_messages ('+columns+')'); c.commit()
        entry={'build_seconds':time.perf_counter()-started,'size_before':before,'size_after':path.stat().st_size,'queries':{}}
        queries=[('absent',plans[0]['sql'],plans[0]['parameters']),('source_severity',plans[1]['sql'],plans[1]['parameters'])]
        sql,params=plans[0]['sql'],plans[0]['parameters']
        present=list(params); present[-3]='192.0.2.2'
        queries.append(('present',sql,present))
        queries.append(('no_source',sql.replace(' AND syslog_messages.source_address = ?',''),params[:-3]+params[-2:]))
        for label, extra in [('unlinked','device_id IS NULL'),('parse_unknown',"parse_status = 'UNKNOWN'"),('severity_unknown','severity IS NULL')]:
            queries.append((label,sql.replace('syslog_messages.source_address = ?', 'syslog_messages.'+extra),params[:-3]+params[-2:]))
        c.close()
        for label, query, args in queries:
            samples=[]; digest=None
            for repetition in range(4):
                db=sqlite3.connect(path); count=[0]
                def progress(): count[0]+=100; return 0
                db.set_progress_handler(progress,100)
                t=time.perf_counter(); cpu=time.thread_time(); rows=db.execute(query,args).fetchall()
                samples.append({'connection_fresh':True,'wall_ms':(time.perf_counter()-t)*1000,'cpu_ms':(time.thread_time()-cpu)*1000,'instructions_approx':count[0],'rows':len(rows)})
                digest=hashlib.sha256(repr(rows).encode()).hexdigest()
                if repetition==0:
                    plan=db.execute('EXPLAIN QUERY PLAN '+query,args).fetchall()
                    # Same connection repeat distinguishes SQLite page-cache warmth.
                    count[0]=0; t=time.perf_counter(); cpu=time.thread_time(); db.execute(query,args).fetchall()
                    warm={'wall_ms':(time.perf_counter()-t)*1000,'cpu_ms':(time.thread_time()-cpu)*1000,'instructions_approx':count[0]}
                    if rows and label=='present':
                        cursor=rows[-1]; paged=query.replace(' ORDER BY',' AND (syslog_messages.received_at, syslog_messages.id) < (?, ?) ORDER BY')
                        paged_args=args[:-2]+[cursor[1],cursor[0]]+args[-2:]
                        page=db.execute(paged,paged_args).fetchall()
                        entry['pagination']={'plan':db.execute('EXPLAIN QUERY PLAN '+paged,paged_args).fetchall(),'digest':hashlib.sha256(repr(page).encode()).hexdigest(),'disjoint':not ({r[0] for r in page}&{r[0] for r in rows})}
                db.close()
            entry['queries'][label]={'plan':plan,'fresh_samples':samples,'same_connection_warm':warm,'digest':digest}
        db=sqlite3.connect(path); db.execute('PRAGMA foreign_keys=ON'); db.execute('PRAGMA synchronous=FULL')
        assert db.execute('PRAGMA journal_mode').fetchone()[0]=='delete'
        row=list(db.execute('SELECT * FROM syslog_messages LIMIT 1').fetchone()); names=[r[1] for r in db.execute('PRAGMA table_info(syslog_messages)')]
        ix=names.index('id'); maximum=db.execute('SELECT max(id) FROM syslog_messages').fetchone()[0]
        times=[]; start=time.perf_counter()
        for i in range(200):
            time.sleep(max(0,start+i*.05-time.perf_counter()))
            row[ix]=maximum+i+1; t=time.perf_counter()
            db.execute('INSERT INTO syslog_messages VALUES ('+','.join('?' for _ in row)+')',row); db.commit()
            times.append((time.perf_counter()-t)*1000)
        entry['ingestion']={'mode':'SQL single-row FULL commits, paced 20/s for 10s; excludes UDP/parser/application writer admission','events':200,'elapsed_seconds':time.perf_counter()-start,'commit_ms':times}
        entry['integrity']=db.execute('PRAGMA integrity_check').fetchone()[0]; entry['fk_violations']=db.execute('PRAGMA foreign_key_check').fetchall(); db.close()
        result['variants'][name]=entry
        (out/'results.json').write_text(json.dumps(result,indent=2))
    baseline=result['variants']['baseline']
    for entry in result['variants'].values():
        assert all(entry['queries'][q]['digest']==baseline['queries'][q]['digest'] for q in baseline['queries'])
        assert entry['pagination']['digest']==baseline['pagination']['digest'] and entry['pagination']['disjoint']
    result['semantic_comparisons_passed']=True
    (out/'results.json').write_text(json.dumps(result,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('source',type=Path); p.add_argument('evidence',type=Path); p.add_argument('out',type=Path)
    a=p.parse_args(); run(a.source,a.evidence,a.out)
