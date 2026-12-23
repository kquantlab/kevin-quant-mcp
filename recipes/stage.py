"""Operator-only provisioning into an isolated directory. Does not start Worker or launch strategies."""
import os,sys,json,zipfile,io,csv,shutil,sqlite3
from pathlib import Path
root=Path(__file__).resolve().parents[1]
home=root/'staging'
home.mkdir(exist_ok=True)
prod=Path.home()/'AppData/Local/KevinQuantV5'
target=home/'KevinQuantV5'
target.mkdir(exist_ok=True)
if target.resolve()!=target or home.resolve()!=home or target==prod:raise RuntimeError('isolation')
for n in ('catalog.json','sandbox.id'):
 if not (target/n).exists():shutil.copyfile(prod/n,target/n)
os.environ['LOCALAPPDATA']=str(home)
sys.path.insert(0,str(root/'worker'))
import autonomous as a,registry as reg,research_output as output
from v5_anchor import sha,require,S5
assert a.DB.parent==target
a.setup()
fid='f88be25771a779367a38872230423e3b948ab485b38623f6c11fd0e7521bf15d'
meta,b=reg.catalog_bytes(fid)
assert meta['sha256']=='7c91aaf0b084078f1f5360cdc5b76f00f863987cdec37b4a21e2fc08c8558590'
z=zipfile.ZipFile(io.BytesIO(b))
assert z.testzip() is None and len(set(z.namelist()))==len(z.namelist())
d=S5/meta['name'].removesuffix('_results.zip')
snap=d/'snapshot'
run='runs/B_open_exposure/2020-01-02/'
def local(path):
 require(path.resolve()==path and path.is_relative_to(d) and path.stat().st_nlink==1,'PATH')
 return path.read_bytes()
def original(n):
 data=z.read(n)
 require(local(d/n)==data,'ARCHIVE_DIFF')
 return data
ctx=json.loads(original(run+'off/recovery_native_context.json'))
history=json.loads(original('v151_manifest.json'))
assert ctx['completed'] and not ctx['cache_errors'] and not ctx['network_attempts']
assert ctx['cache_hashes']==json.loads(original(run+'r2/recovery_native_context.json'))['cache_hashes']
assert len(ctx['cache_hashes'])==702 and len(ctx['loaded'])==689 and 'DHCNL' not in ctx['loaded']
assert b'Skip DHCNL: empty feature frame' in original(run+'off/run.log')
pins={reg.relative(n+'.csv'):h for n,h in ctx['cache_hashes'].items()}
cache=snap/'s5/momentum_rs_top5_v12_broad_discovery_results/cache'
assert {f.name for f in cache.glob('*.csv')}==set(pins)
files={n:local(cache/n) for n in pins}
entry='v151_native_engine.py'
source=original(entry)
assert sha(source)==history['instrumented_sha256']
source_files={entry:source}
for n in ['inputs/candidate_thresholds.csv','inputs/day2_cutoffs.csv','inputs/original_monthly_universe.json','s5/top5_v12_broad_discovery_liquidity250.py']:
 source_files[n]=local(snap/n)
for f in (snap/'s5/broad_discovery/snapshots').glob('*.csv'):source_files[f.relative_to(snap).as_posix()]=local(f)
origins={n:dict(archive_id=fid,member=n if n==entry else 'snapshot/'+n,proof='archive' if n==entry else 'local_pin_at_registration') for n in source_files}
runner=(root/'recipes/v151.py').read_bytes()
compile(runner,'v151.py','exec')
plans={}
with a.database(True) as c:
 ds=reg.dataset(c,'V151_SNAPSHOT',1,files,pins,meta,'unknown; stored values unchanged','original','QQQ.csv',
     dict(requested=len(ctx['requested']),loaded=len(ctx['loaded']),skipped=sorted(set(ctx['requested'])-set(ctx['loaded'])),scope='V151 only, not V114A'))
 st=reg.put(c,'strategy','V151_B',1,dict(entry=entry,origins=origins,source_sha256=sha(source),
    dependency_sha256=reg.digest({n:sha(v) for n,v in source_files.items() if n!=entry}),required_plans=['V151_B_OFF','V151_B_R2']),source_files)
 pins=dict(data=ds['fingerprint'],strategy=st['fingerprint'],environment=a.box.image())
 refs=['candidate_h30_wealth.csv','candidate_v112_trades.csv','v150_cash_events.csv','v151_execution_audit.csv','fresh_start_summary.csv']
 for mode in ['off','r2']:
    name='V151_B_'+mode.upper()
    expected={n:output.canonical(original(run+mode+'/'+n)) for n in refs}
    if mode=='off':assert [v['rows'] for v in expected.values()]==[1702,413,836,422,1]
    settings=dict(dataset_id='V151_SNAPSHOT',dataset_revision=1,strategy_id='V151_B',strategy_revision=1,
      start='2020-01-02',end='2026-10-09',capital=10000,environment_id=a.box.image(),
      parameters=dict(mode=mode,exposure_pct=95,h30_pct=30,arm='B_open_exposure'))
    summary=next(r for r in csv.DictReader(io.StringIO(original('v151_summary.csv').decode('utf-8-sig'))) if r['variant']=='B_open_exposure' and r['mode']==mode)
    plan=reg.put(c,'plan',name,1,dict(settings=settings,pins=pins,expected=expected,reference_summary=summary['final_wealth'],
      requires=plans['off']['fingerprint'] if mode=='r2' else None),{'runner.py':runner})
    plans[mode]=reg.summary(plan)
    draft=dict(settings,experiment_id='R_V151_B_'+mode.upper(),engine='PYTHON',hypothesis='Strict historical reproduction only',window='custom',plan_id=name,plan_revision=1)
    if mode=='r2':draft['baseline_job_id']='REPLACE_WITH_VERIFIED_OFF_JOB_ID'
    assert reg.bind(c,dict(draft,baseline_job_id='0'*32) if mode=='r2' else draft)['plan']==plan['fingerprint']
    (home/(mode+'.json')).write_text(json.dumps(draft,indent=2))
 for t,n in [('dataset','V151_SNAPSHOT'),('strategy','V151_B')]:reg.fetch(c,t,n,1,verify=True)
 report=dict(dataset=reg.summary(ds),strategy=reg.summary(st),coverage=ds['coverage']['DHCNL.csv'],plans=plans,
     historical_environment={k:ctx[k] for k in ('python','numpy','pandas')},missing_cells=sum(v['missing_cells'] for v in ds['coverage'].values()),
     missing_sessions=sum(v['missing_within_span'] for v in ds['coverage'].values()))
 assert not c.execute('select count(*) from runs').fetchone()[0]
 (home/'registration.json').write_text(json.dumps(report,indent=2))
 (home/'coverage.json').write_text(json.dumps(ds,indent=2))
 print(ds['rows'],ds['start'],ds['end'],report['coverage'],ds['fingerprint'],st['fingerprint'])
(target/'registry.enabled').write_bytes(b'registry-v1')
