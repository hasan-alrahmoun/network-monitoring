import hashlib,json,math
from collections import Counter,defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]; OUT=ROOT/'.venv-p2-diagnostics'
def summary(rows,key):
    values=sorted(r[key] for r in rows if r.get(key) is not None)
    return None if not values else dict(n=len(values),p95=values[math.ceil(.95*len(values))-1],max=values[-1])
result={}
for folder in ('windows-targeted','windows-scheduling'):
    path=OUT/folder; rows=[json.loads(l) for l in (path/'stages.jsonl').read_text().splitlines()]
    stages=defaultdict(list)
    for r in rows: stages[r['stage']].append(r)
    clients=json.loads((path/'client.json').read_text())
    writer={};transactions=[]
    for r in rows:
        tid=r['thread']
        if r['stage']=='sql_transaction' and r.get('sql_verb')=='BEGIN':writer[tid]=dict(start=r['end_monotonic']-r['wall_ms']/1000,insert=False)
        if r['stage']=='sql_business' and r.get('sql_verb')=='INSERT' and tid in writer:writer[tid]['insert']=True
        if r['stage']=='native_commit' and tid in writer:
            transaction=writer.pop(tid)
            if transaction['insert']:transactions.append(dict(wall_ms=(r['end_monotonic']-transaction['start'])*1000,commit_ms=r['wall_ms'],id=r['id']))
    result[folder]=dict(statuses=dict(Counter(str(r['status']) for r in clients)),http_ms=summary(clients,'http_ms'),stages={name:dict(wall_ms=summary(values,'wall_ms'),cpu_ms=summary(values,'cpu_ms')) for name,values in stages.items()},insert_transactions=dict(wall_ms=summary(transactions,'wall_ms'),commit_ms=summary(transactions,'commit_ms'),slowest=sorted(transactions,key=lambda r:r['wall_ms'])[-3:]))
(OUT/'windows-summary.json').write_text(json.dumps(result,indent=2))
before=json.loads((OUT/'preservation-before.json').read_text()); changed=[p for p,h in before.items() if hashlib.sha256(Path(p).read_bytes()).hexdigest()!=h]
(OUT/'preservation-after.json').write_text(json.dumps(dict(files=len(before),changed=changed),indent=2))
assert not changed,changed
print(json.dumps(result['windows-scheduling'],indent=2))
