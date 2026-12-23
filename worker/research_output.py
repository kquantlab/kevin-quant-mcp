"""Bounded UTF-8 file protocol; the only path back from Docker is stdout."""
import json,csv,io,math,re,difflib
import archive_push,registry
from v5_anchor import sha,require
# Runs in Docker. No host output directory. The parent validates all names again.
WRAP="""import os,json,sys,pathlib,contextlib,runpy,ctypes,errno,traceback
def restrict_exec():
    lib=ctypes.CDLL('libseccomp.so.2')
    lib.seccomp_init.restype=ctypes.c_void_p
    ctx=ctypes.c_void_p(lib.seccomp_init(ctypes.c_uint32(0x7fff0000)))
    if not ctx:raise RuntimeError('seccomp initialization')
    for call in (b'execve',b'execveat'):
        nr=lib.seccomp_syscall_resolve_name(call)
        if nr<0 or lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,nr,0):raise RuntimeError('exec filter')
    if lib.seccomp_load(ctx):raise RuntimeError('seccomp load')
    lib.seccomp_release(ctx)
restrict_exec()
out=pathlib.Path('/tmp/out')
out.mkdir()
os.environ['RESEARCH_OUTPUT']=str(out)
src=pathlib.Path('/tmp/experiment.py')
src.write_text(%r,encoding='utf8')
failed=False
try:runpy.run_path(str(src),run_name='__main__')
except BaseException:
    traceback.print_exc()
    failed=True
"""
FOOT="""
data={}
for p in sorted(out.iterdir()):
    if p.is_file() and not p.is_symlink() and p.suffix in ('.csv','.json','.txt','.md'):
        if p.stat().st_size>8000000 or len(data)>=48:raise ValueError('artifact limit')
        data[p.name]=p.read_bytes().decode('utf8')
print(json.dumps({'artifacts':data,'failed':failed},ensure_ascii=False,allow_nan=False))
"""
def wrap(src):return WRAP%src+FOOT
def name(n):
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}\.(csv|json|txt|md)',n) and registry.relative(n),'ARTIFACT_NAME')
    return n
def canonical(b):
    rows=list(csv.reader(io.StringIO(b.decode('utf-8-sig'),newline=''),strict=True))
    require(rows and len(rows[0]) and all(len(r)==len(rows[0]) for r in rows),'CSV_SCHEMA')
    return dict(rows=len(rows)-1,sha256=registry.digest(rows))
def evidence(data):
    result={}
    for n,b in data.items():
        if not n.endswith('.csv'):continue
        rows=list(csv.DictReader(io.StringIO(b.decode('utf-8-sig'))))
        if not rows:continue
        cols=set(rows[0]);checks={}
        for a,bcol in [('signal_date','trade_date'),('signal_date','entry_date')]:
            if {a,bcol}<=cols:
                valid=[(x[a],x[bcol]) for x in rows if all(re.fullmatch(r'\d{4}-\d\d-\d\d',x.get(k) or '') for k in (a,bcol))]
                checks['timing_review']=dict(checked=len(valid),same_or_earlier=sum(y<=x for x,y in valid))
        if {'cash_before','cash_after','cash_delta'}<=cols:
            vals=[tuple(float(x[k]) for k in ('cash_before','cash_after','cash_delta')) for x in rows if all(x[k] for k in ('cash_before','cash_after','cash_delta'))]
            checks['cash']=dict(checked=len(vals),equation_flags=sum(not math.isclose(a+d,z,abs_tol=1e-7) for a,z,d in vals),
                continuity_flags=sum(not math.isclose(x[1],y[0],abs_tol=1e-7) for x,y in zip(vals,vals[1:])))
        for k in ('shares','commission','slippage_cost','entry_slippage_cost','exit_slippage_cost','open_exposure','invested_pct'):
            if k in cols:
                xs=[float(x[k]) for x in rows if x[k] and math.isfinite(float(x[k]))]
                if xs:checks[k]=dict(count=len(xs),min=min(xs),max=max(xs),fractional=sum(not x.is_integer() for x in xs) if k=='shares' else None)
        result[n]=dict(rows=len(rows),observed=checks)
    return result
def finish(folder,reply,plan):
    data=reply['artifacts']
    require(type(data)==dict and len(data)<=48 and len(set(n.lower() for n in data))==len(data),'ARTIFACTS')
    raw={name(n):x.encode() for n,x in data.items() if type(x)==str}
    require(len(raw)==len(data) and sum(map(len,raw.values()))<=12000000,'ARTIFACT_LIMIT')
    dest=folder/'output';dest.mkdir()
    for n,b in raw.items():
        archive_push.scan(b)
        require(len(b)<=8000000 and b'\0' not in b,'ARTIFACT_SIZE')
        with (dest/n).open('xb') as f:f.write(b)
    require(not reply.get('failed'),'SCRIPT_FAILED')
    require('metrics.json' in raw,'METRICS_REQUIRED')
    result=dict(metrics=json.loads(raw['metrics.json']),artifacts={n:sha(b) for n,b in raw.items()},
       observed=evidence(raw),deployment_allowed=False,unverified=['point_in_time','adjustments','survivorship','oos','broker_fills','causality','stop_gap'])
    if 'finding.json' in raw:
        finding=json.loads(raw['finding.json'])
        require(type(finding)==dict and set(finding)=={'conclusion','next_step','evidence'} and
                all(type(v)==str and v.strip() and len(v.encode())<=900 for v in finding.values()),'FINDING_SCHEMA')
        result['finding']=finding
    if plan:
        expected=plan['expected']
        actual={n:canonical(raw[n]) if n in raw else None for n in expected}
        audit=dict(actual=actual,expected=expected,matched=expected==actual)
        (folder/'gate.json').write_text(json.dumps(audit),encoding='utf8')
        require(expected and actual==expected,'BASELINE_MISMATCH')
        result['baseline_match']=True
    return result

def finding(status,reason=None,result=None):
    if result and result.get('finding'):
        return dict(source='unverified_script',**result['finding'])
    if status=='completed':
        return dict(source='execution_only',conclusion='Strict reference matched' if result and result.get('baseline_match') else 'Outputs collected; interpretation pending',
                    evidence='result.json',next_step='Review time alignment, costs, OOS and risk before drawing a conclusion.')
    return dict(source='execution_only',conclusion=status,evidence=reason or status,
                next_step='Inspect failure evidence and input fingerprints. No automatic retry.')
def archive(c,key,row,folder):
    import autonomous as a
    p=row['spec'];src=a.code(c,p['experiment_id'],p['revision'])['source']
    require(sha(src.encode())==p['sha256'],'SOURCE_CHANGED')
    out={'strategy.py':src.encode(),'run.json':a.encode(row),'static.json':a.encode(p['audit'])}
    old=a.code(c,p['experiment_id'],p['revision']-1)['source'] if p['revision']>1 else ''
    out['diff.txt']=''.join(difflib.unified_diff(old.splitlines(True),src.splitlines(True))).encode()
    for n,h in row.get('evidence',{}).items():
        require(n in ('terminal.log','gate.json','result.json') or n.startswith('output/') and name(n[7:]),'EVIDENCE_NAME')
        f=folder/n
        require(f.resolve()==f and f.is_file() and f.stat().st_nlink==1,'EVIDENCE_PATH')
        data=f.read_bytes()
        require(sha(data)==h,'EVIDENCE_CHANGED')
        out[n]=data
    if row['status']=='completed':
        require(sha(out['result.json'])==row['result_sha256'],'RESULT_HASH')
        for n,h in json.loads(out['result.json'])['artifacts'].items():require(sha(out['output/'+name(n)])==h,'ARTIFACT_HASH')
    if p.get('strategy_id'):
        st=registry.fetch(c,'strategy',p['strategy_id'],p['strategy_revision'])
        require(st['fingerprint']==p['pins']['strategy'],'STRATEGY_CHANGED')
        out['strategy_manifest.json']=a.encode(st)
        for n,h in st['files'].items():
            if n.endswith('.py'):out['imported/'+registry.relative(n)]=registry.blob(h)
    ds=registry.fetch(c,'dataset',p['dataset_id'],p['dataset_revision'])
    require(ds['fingerprint']==p['pins']['data'],'INPUT_CHANGED')
    out['dataset_manifest.json']=a.encode(ds)
    for b in out.values():archive_push.scan(b)
    return out
def seal(folder):
    result={}
    for f in [folder/'terminal.log',folder/'gate.json',folder/'result.json',*(folder/'output').glob('*')]:
        if f.is_file() and f.resolve()==f:
            b=f.read_bytes()
            try:archive_push.scan(b)
            except archive_push.Blocked:continue
            result[f.relative_to(folder).as_posix()]=sha(b)
    return result
