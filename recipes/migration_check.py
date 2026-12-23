"""Rehearsal only. No production writes. No full backup of research data in deliverable."""
import sqlite3,json,hashlib,os,sys,tempfile,shutil
from pathlib import Path
from contextlib import closing
root=Path(__file__).resolve().parents[1]
stage=root/'staging/KevinQuantV5'
live=Path.home()/'AppData/Local/KevinQuantV5'
stock=Path.home()/'Documents/kevin-quant-stock'
os.environ['KEVIN_STOCK_ROOT']=str(stock)
os.environ['LOCALAPPDATA']=str(stage.parent)
sys.path.insert(0,str(root/'worker'))
import autonomous as a,registry as r
def ro(p):return sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)
def state(c):
 return [c.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall() for t in ('objects','runs')]
def fp(x):return hashlib.sha256(repr(x).encode()).hexdigest()
report={}
with closing(ro(stock/'database/research.db')) as s:
 assert s.execute('pragma quick_check').fetchone()[0]=='ok'
 ids=set(x[0] for x in s.execute("select experiment_id from experiments union select experiment_id from lab_runs where state='completed'"))
 assert {'E%03d'%x for x in range(19)}<=ids
 report['S6']=dict(check='ok',history='E000-E018',counts={t:s.execute('select count(*) from '+t).fetchone()[0] for t in ('experiments','lab_runs','research_memory','lab_memory')})
with closing(ro(live/'lab.sqlite3')) as c,closing(ro(stage/'lab.sqlite3')) as incoming,closing(sqlite3.connect(':memory:')) as shadow:
 c.backup(shadow)
 assert shadow.execute('pragma integrity_check').fetchone()[0]=='ok'
 before=state(shadow)
 assert not incoming.execute('select 1 from runs').fetchone()
 rows=incoming.execute('select kind,id,body from objects').fetchall()
 assert len(rows)==4
 for kind,key,body in rows:
    assert kind in ('dataset','strategy','plan')
    data=json.loads(body)
    assert key==r.key(data['id'],data['revision'])
    r.fetch(incoming,kind,data['id'],data['revision'],verify=True)
 shadow.execute('SAVEPOINT migration')
 for _ in range(2):
    for kind,key,body in rows:a.add(shadow,kind,key,json.loads(body))
 after=state(shadow)
 assert before[1]==after[1] and before[0]==after[0][:len(before[0])] and len(after[0])==len(before[0])+4
 shadow.execute('ROLLBACK TO migration')
 assert before==state(shadow)
 report['V5']=dict(check='ok',runs=len(before[1]),objects=len(before[0]),notes=sum(k=='note' for k,_,_ in before[0]),
    fingerprint_before=fp(before),fingerprint_after_rollback=fp(state(shadow)),new_objects=4,ddl=0,action='in-memory rehearsal only')
report['disabled_in_live']=not (live/'registry.enabled').exists()
print(report)
(root/'evidence/migration.json').write_text(json.dumps(report,indent=2))
