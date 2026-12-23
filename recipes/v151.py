"""Pinned experiment source, runs ONLY inside the offline sandbox."""
import os,sys,types,pathlib,json,runpy,ast,shutil,csv,hashlib
from pathlib import Path
p=json.loads(os.environ['PLAN'])
mode=p['parameters']['mode']
assert mode in ('off','r2')
strategy=Path('/research/strategy')
src=strategy/'v151_native_engine.py'
inp=strategy/'inputs'
work=Path('/tmp/working')
work.mkdir()
os.chdir(work)
dest=work/'results'
dest.mkdir()
s5=work/'s5'
s5.mkdir()
for item in (strategy/'s5').iterdir():(s5/item.name).symlink_to(item)
price=s5/'momentum_rs_top5_v12_broad_discovery_results'
price.mkdir()
(price/'cache').symlink_to('/research/data')
# Windows absolute path strings from the historical script are literal Linux names.
for n in ast.parse(src.read_text(encoding='utf-8-sig')).body:
    if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('S5_IMPORT_DIR','SCRIPT_DIR'):
        alias=ast.literal_eval(n.value.args[0])
        assert '/' not in alias and alias.startswith('C:\\')
        Path(alias).symlink_to(s5 if n.targets[0].id=='S5_IMPORT_DIR' else inp)
sys.path.insert(0,str(s5))
def deny(*args,**kw):raise RuntimeError('OFFLINE')
for mod in ('matplotlib','matplotlib.pyplot','yfinance'):sys.modules[mod]=types.ModuleType(mod)
sys.modules['matplotlib'].pyplot=sys.modules['matplotlib.pyplot']
sys.modules['yfinance'].download=deny
universe=str(inp/'original_monthly_universe.json')
os.environ.update(REC_RUN_DIR=str(dest),REC_UNIVERSE_JSON=universe,V151_ARM='B_open_exposure',V114_MODE=mode,
                  V114_COOLDOWN='20',V114_MAX_WEIGHT='0.25',V114_REBALANCE_TARGET='0.20')
sys.argv=[str(src),'--start',p['start'],'--end',p['end'],'--capital','10000','--max-exposure','0.95',
          '--execution-mode','daily','--no-refresh-cache','--candidate-thresholds',str(inp/'candidate_thresholds.csv'),
          '--day2-cutoffs',str(inp/'day2_cutoffs.csv'),'--universe-json',universe]
runpy.run_path(str(src),run_name='__main__')
ctx=json.loads((dest/'recovery_native_context.json').read_text())
assert ctx['completed'] and not ctx['network_attempts'] and not ctx['cache_errors']
assert ctx['cache_hashes']=={f.stem:hashlib.sha256(f.read_bytes()).hexdigest() for f in Path('/research/data').glob('*.csv')}
assert 'DHCNL' not in ctx['loaded'] and len(ctx['loaded'])==689
out=Path('/tmp/out')
for f in dest.iterdir():
    if f.suffix in ('.json','.csv') and f.name!='recovery_top20_daily.csv':shutil.copyfile(f,out/f.name)
with (out/'fresh_start_summary.csv').open(encoding='utf-8-sig') as stream:summary=next(csv.DictReader(stream))
(out/'metrics.json').write_text(json.dumps({k:float(summary[k]) for k in ('final_wealth','profit','total_return_pct','max_drawdown_pct','sharpe')}))
