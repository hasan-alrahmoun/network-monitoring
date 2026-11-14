"""Narrow candidate-index semantics and captured-evidence checks; no production writes."""
import json, sqlite3, unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class CandidateChecks(unittest.TestCase):
    def test_tied_time_keyset_and_filters(self):
        c=sqlite3.connect(':memory:')
        c.executescript('CREATE TABLE events(id INTEGER PRIMARY KEY, source_address TEXT, received_at INTEGER, severity INTEGER, device_id INTEGER, parse_status TEXT); CREATE INDEX time_index ON events(received_at);')
        c.executemany('INSERT INTO events VALUES(?,?,?,?,?,?)',[(1,'192.0.2.2',10,1,None,'UNKNOWN'),(2,'192.0.2.2',10,2,5,'SUCCESS'),(3,'192.0.2.2',10,None,None,'FAILED'),(4,'192.0.2.3',11,1,5,'SUCCESS')])
        def capture():
            base="SELECT id,received_at FROM events WHERE source_address='192.0.2.2' AND received_at BETWEEN 0 AND 20"
            first=c.execute(base+' ORDER BY received_at DESC,id DESC LIMIT 2').fetchall()
            last=c.execute(base+' AND (received_at,id)<(?,?) ORDER BY received_at DESC,id DESC LIMIT 2',(first[-1][1],first[-1][0])).fetchall()
            filters=[c.execute(base+' AND '+condition+' ORDER BY received_at DESC,id DESC').fetchall() for condition in ('severity=1','severity IS NULL','device_id IS NULL',"parse_status='FAILED'")]
            return first,last,filters
        baseline=capture(); self.assertEqual(baseline[:2],([(3,10),(2,10)],[(1,10)]))
        for columns in ('source_address,received_at','source_address,received_at,id','source_address,severity,received_at,id'):
            c.execute('CREATE INDEX candidate ON events('+columns+')'); self.assertEqual(capture(),baseline); c.execute('DROP INDEX candidate')
    def test_captured_results_and_integrity(self):
        result=json.loads((ROOT/'.venv-p2-diagnostics/arch-index-results.json').read_text())
        self.assertTrue(result['semantic_comparisons_passed'])
        for v in result['variants'].values():
            self.assertEqual(v['integrity'],'ok'); self.assertEqual(v['fk_violations'],[]); self.assertTrue(v['pagination']['disjoint'])
    def test_acceptance_exception_retained(self):
        records=json.loads((ROOT/'.venv-pb14-campaign/artifacts/windows-r1-syslog20/client.json').read_text())['nominal']
        inventory=[r for r in records if r['route']=='snmp-inventory']
        self.assertEqual(len(inventory),693)
        self.assertEqual(sum(r['status']==503 for r in inventory),1)
        self.assertGreater(1/693,.001)

if __name__=='__main__':unittest.main()
