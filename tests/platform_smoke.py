"""Only synthetic scripts may enter the run queue. No live Worker or backup thread."""
from pathlib import Path
import os,sys,tempfile,shutil,threading,json,time,zipfile,sqlite3
root=Path(__file__).resolve().parents[1]
temp=tempfile.TemporaryDirectory()
home=Path(temp.name).resolve()
os.environ['LOCALAPPDATA']=str(home)
sys.path.insert(0,str(root/'worker'))
import autonomous as a,registry as r,research_output as o,v5_catalog as cat,archive_push,local_archive
stage=root/'staging/KevinQuantV5'
assert a.HOME.parent==home
a.HOME.mkdir()
for n in ('lab.sqlite3','sandbox.id','catalog.json'):shutil.copyfile(stage/n,a.HOME/n)
# Read-only reference blobs from staged directory. New synthetic blobs go into the temp store.
a.setup()
def use(n,**kw):
    x=a.dispatch(n,kw,'research.autonomous')
    if x.get('error')=='V5_INVALID_OR_UNAVAILABLE' and n in a.READ:a.action(n,kw)
    assert 'error' not in x,(n,x)
    return x
def reject(n,**kw):
    x=a.dispatch(n,kw,'research.autonomous')
    assert 'error' in x,(n,x)
    return x['error']
assert a.dispatch('list_datasets',{},None)['error']=='CONSENT_REQUIRED'
assert reject('list_datasets')=='REGISTRY_NOT_ENABLED'
(a.HOME/'registry.enabled').write_bytes(b'registry-v1')
assert use('list_datasets')['total']==1
assert use('inspect_data_coverage',dataset_id='V151_SNAPSHOT',revision=1,symbol='DHCNL')['rows'][0]['rows']==8
assert use('search_datasets',keyword='V151')['total']==1
assert use('inspect_plan',plan_id='V151_B_R2',revision=1)['requires']==use('inspect_plan',plan_id='V151_B_OFF',revision=1)['fingerprint']
print('PASS discovery, permission, plan prerequisite')
fixture=home/'catalog';fixture.mkdir()
cat.S5=fixture
zname='fixture.zip'
raw=b'Date,open,high,low,close,volume\n2020-01-02,1,2,1,2,50\n2020-01-03,2,3,1,3,60\n'
with zipfile.ZipFile(fixture/zname,'w') as z:
    z.writestr('data/X.csv',raw)
    z.writestr('hash.json',json.dumps({'X.csv':a.sha(raw)}))
    z.writestr('wrong.json',json.dumps({'X.csv':'0'*64}))
    z.writestr('alpha.py','value=7')
    z.writestr('beta.py','value=8')
    z.writestr('control.csv','date,equity\n2020-01-02,10000\n')
cat.install([zname])
fid=cat.search('fixture')['rows'][0]['file_id']
args=dict(file_id=fid,prefix='data/',dataset_id='SMOKE',revision=1,adjustment='synthetic')
assert reject('import_dataset',**args,hash_member='wrong.json')=='HISTORY_HASH'
use('import_dataset',**args,hash_member='hash.json')
assert use('verify_dataset',dataset_id='SMOKE',revision=1)['checked']==1
for i,m in enumerate(['alpha.py','beta.py'],1):
    src=dict(entry='entry.py',strategy_id='SMOKE',revision=i,sources={'entry.py':dict(file_id=fid,member=m)})
    use('import_strategy',**src)
    assert use('verify_strategy',strategy_id='SMOKE',revision=i)['checked']==1
assert 'value=8' in use('diff_strategy',strategy_id='SMOKE',revision=2,previous=1)['rows']
assert reject('import_strategy',**dict(src,revision=1))=='IMMUTABLE_CONFLICT'
reject('import_strategy',**dict(src,sources={'../bad.py':dict(file_id=fid,member='beta.py')}))
print('PASS catalog import, hashes, version conflict, traversal, diff')
settings=dict(dataset_id='SMOKE',dataset_revision=1,strategy_id='SMOKE',strategy_revision=1,
              environment_id=a.box.image(),start='2020-01-02',end='2020-01-03',capital=10000,parameters={})
def draft(eid,**kw):
    return dict(settings,experiment_id=eid,engine='PYTHON',window='custom',hypothesis='deterministic smoke',**kw)
reject('create_experiment',**dict(draft('R_TEST'),start='2000-01-01'))
reject('create_experiment',**dict(draft('R_TEST'),environment_id='latest'))
script="""import sys,json,os,pathlib,runpy,platform,numpy,pandas
p=pathlib.Path
assert not p('/var/run/docker.sock').exists() and os.getuid()==65534 and os.listdir('/sys/class/net')==['lo']
assert not any(k for k in os.environ if any(w in k.upper() for w in ['TOKEN','SECRET','PASSWORD','IBKR','API_KEY']))
assert 'NoNewPrivs:\\t1' in p('/proc/self/status').read_text()
assert 'CapEff:\\t0000000000000000' in p('/proc/self/status').read_text()
import subprocess
try:subprocess.run(['/bin/true'])
except PermissionError:pass
else:raise RuntimeError('secondary exec allowed')
assert len(p('/research/data/X.csv').read_text().splitlines())==3
assert runpy.run_path('/research/strategy/entry.py')['value']==7
for f in ('/research/data/X.csv','/research/strategy/entry.py','/etc/test'):
 try:p(f).write_text('overwrite')
 except OSError:pass
 else:raise RuntimeError('WRITABLE')
out=p(os.environ['RESEARCH_OUTPUT'])
print('ENV',platform.python_version(),numpy.__version__,pandas.__version__)
(out/'equity.csv').write_text('date,equity\\n2020-01-02,10000\\n')
(out/'trades.csv').write_text('signal_date,trade_date,shares\\n2020-01-02,2020-01-03,1\\n')
(out/'metrics.json').write_text(json.dumps({'final':10000}))
"""
def submit(eid):
    data=dict(experiment_id=eid,revision=1)
    v=use('validate_script',**data)
    assert v['valid'],v
    return dict(data,request_id='TEST000_'+eid,expected_sha256=v['sha256'])
def wait(k,expected):
    for _ in range(400):
        x=use('experiment_status',job_id=k)
        if x['status'] not in ('queued','running'):break
        time.sleep(.2)
    if x['status']!=expected:print(use('experiment_logs',job_id=k)['rows'][-400:])
    assert x['status']==expected,(x['status'],x.get('reason'))
    return x
def start(args):
    assert args['experiment_id'] in ('R_BAD','R_MATCH','R_AFTER','R_FREE')
    return use('run_experiment',**args)['job_id']
with a.database(True) as c:
    pins=r.bind(c,settings)
    def plan(n,wealth,req=None):
        return r.put(c,'plan',n,1,dict(settings=settings,pins=pins,requires=req,expected={'equity.csv':o.canonical(('date,equity\n2020-01-02,'+wealth+'\n').encode())}),{'runner.py':script.encode()})
    good=plan('GOOD','10000')
    plan('NEXT','10000',good['fingerprint'])
    plan('BAD','10000.0')
for n,e in [('BAD','R_BAD'),('GOOD','R_MATCH')]:
    use('create_experiment',**draft(e,plan_id=n,plan_revision=1))
    assert reject('write_research_script',experiment_id=e,base_revision=1,source='pass')=='PLAN_FROZEN'
bad=start(submit('R_BAD'))
assert wait(bad,'failed')['reason']=='BASELINE_MISMATCH'
assert 'actual' in use('experiment_results',job_id=bad,member='gate.json')['rows']
use('create_experiment',**draft('R_BLOCK',plan_id='NEXT',plan_revision=1,baseline_job_id=bad))
assert reject('run_experiment',**submit('R_BLOCK'))=='BASELINE_REQUIRED'
print('PASS immutable plan, precision mismatch, failure retention, blocked downstream')
args=submit('R_MATCH')
k=start(args)
assert use('run_experiment',**args)['duplicate']
wait(k,'completed')
print(use('experiment_logs',job_id=k)['rows'].strip())
use('create_experiment',**draft('R_AFTER',plan_id='NEXT',plan_revision=1,baseline_job_id=k))
second=start(submit('R_AFTER'))
wait(second,'completed')
assert use('compare_runs',job_ids=[k,second])['rows'][1]['delta_vs_first']['final']==0
assert use('record_finding',job_id=bad,conclusion='Failed reference',evidence='gate.json',next_step='review')['status']=='saved'
use('create_experiment',**draft('R_FREE'))
use('write_research_script',experiment_id='R_FREE',base_revision=0,source=script)
wait(start(submit('R_FREE')),'completed')
assert use('register_plan',plan_id='FROM_ZIP',revision=1,experiment_id='R_FREE',code_revision=1,file_id=fid,members={'equity.csv':'control.csv'})['expected']==good['expected']
assert use('list_plans')['total']==6
assert use('read_dataset',dataset_id='SMOKE',revision=1,symbol='X')['rows']==raw.decode()
with tempfile.TemporaryDirectory() as inp,tempfile.TemporaryDirectory() as dst:
    partial="from pathlib import Path\nPath('/tmp/out/partial.csv').write_text('a\\n1\\n')\nraise RuntimeError('fixture failure')"
    reply=a.box.execute(o.wrap(partial),threading.Event(),Path(inp).resolve(),{},artifacts=True,limit=20)
    try:o.finish(Path(dst),reply,None)
    except ValueError as exc:assert str(exc)=='SCRIPT_FAILED'
    else:raise AssertionError('partial result accepted')
    assert (Path(dst)/'output/partial.csv').read_bytes()==b'a\n1\n'
print('PASS script failure preserves partial CSV')
with zipfile.ZipFile(fixture/'async.zip','w') as z:
    z.writestr('data/X.csv',raw)
    z.writestr('hash.json',json.dumps({'X.csv':a.sha(raw)}))
    z.writestr('padding.txt','x'*2000001)
cat.install(['async.zip'])
async_args=dict(prefix='data/',revision=1,adjustment='synthetic',file_id=cat.search('async')['rows'][0]['file_id'],dataset_id='ASYNC',hash_member='hash.json')
for _ in range(60):
    status=use('import_dataset',**async_args)
    if status['status']!='pending':break
    time.sleep(.2)
assert status['status']=='registered'
print('PASS async snapshot import and polling')
print('PASS offline Docker, environment, immutable inputs, successful gate, duplicate, free script, comparison, finding')
local_archive.snapshot=lambda *_:a.records()
hashes={}
info=local_archive.sync(home,home,hashes)
assert info['records']==5 and local_archive.sync(home,home)['new_commits']==0
archive_push.audit(lambda *args:local_archive.git(home/'research-archive',*args),info['head'],hashes)
print('PASS synthetic local Git archive + pre-push audit',info['records'])
assert len(use('research_history',kind='jobs')['rows'])==4
assert use('research_history',kind='finding')['total']==4
temp.cleanup()
