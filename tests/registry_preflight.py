"""Do not import or execute the historical module or the plan runner."""
from pathlib import Path
import json,sys,os,tempfile,threading,sqlite3
root=Path(__file__).resolve().parents[1]
os.environ['LOCALAPPDATA']=str(root/'staging')
os.environ['KEVIN_STOCK_ROOT']=str(Path.home()/'Documents/kevin-quant-stock')
sys.path.insert(0,str(root/'worker'))
import autonomous as a,registry as r,research_output as o
probe="""import hashlib,sys,os,json,platform,ast,pandas,numpy
from pathlib import Path
d=Path('/research/data')
s=Path('/research/strategy')
def h(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert len(list(d.glob('*.csv')))==702
assert list(Path('/research').iterdir()) and not Path('/var/run/docker.sock').exists()
for f in s.rglob('*.py'):
    compile(f.read_bytes(),str(f),'exec')
paths={}
for n in ast.parse((s/'v151_native_engine.py').read_bytes()).body:
 if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('S5_IMPORT_DIR','SCRIPT_DIR'):
    alias=ast.literal_eval(n.value.args[0])
    assert '/' not in alias and len(alias.encode())<256
    paths[n.targets[0].id]=len(alias)
assert len(paths)==2
result=dict(cache={p.name:h(p) for p in d.glob('*.csv')},sources={p.relative_to(s).as_posix():h(p) for p in s.rglob('*') if p.is_file()},
 python=platform.python_version(),numpy=numpy.__version__,pandas=pandas.__version__,os=platform.system(),arch=platform.machine(),aliases=paths)
Path('/tmp/out/probe.json').write_text(json.dumps(result))
"""
with a.database() as c,tempfile.TemporaryDirectory() as tmp:
 settings=json.loads((root/'staging/off.json').read_text())
 pins=r.bind(c,settings,Path(tmp).resolve())
 assert a.box.image()==pins['environment']
 assert c.execute('select count(*) from runs').fetchone()[0]==0
 for name in ('V151_B_OFF','V151_B_R2'):
    plan=r.fetch(c,'plan',name,1,verify=True)
    check=a.box.execute(r.blob(plan['files']['runner.py']).decode(),threading.Event(),limit=15,expected=pins['environment'])
    assert check['valid'],check
 reply=a.box.execute(o.wrap(probe),threading.Event(),Path(tmp).resolve(),{},limit=90,artifacts=True,expected=pins['environment'])
 assert not reply['failed']
 data=json.loads(reply['artifacts']['probe.json'])
 for k,kind,id in [('cache','dataset','V151_SNAPSHOT'),('sources','strategy','V151_B')]:
    values=data.pop(k)
    assert values==r.fetch(c,kind,id,1)['files']
    data[k+'_count']=len(values)
 assert c.execute('select count(*) from runs').fetchone()[0]==0
 data.update(pins=pins,mode='compile and input hash only',jobs=0)
 (root/'evidence/registry_preflight.json').write_text(json.dumps(data,indent=2))
 print(data)
