"""Append-only V5 manifests. No user supplied host paths or executable host plugins."""
import csv,io,json,re,math,datetime,difflib,zipfile,threading
from pathlib import Path
import v5_catalog as cat, v5_box as box, archive_push
from v5_anchor import sha,require
READ=set("list_datasets search_datasets inspect_dataset verify_dataset inspect_data_coverage list_strategies inspect_strategy read_strategy_source verify_strategy diff_strategy inspect_plan list_environments".split())
READ.update({'list_plans','read_dataset'})
WRITE={'import_strategy','import_dataset','register_plan'}
def enabled():
    flag=box.HOME/'registry.enabled'
    return flag.resolve()==flag and flag.is_file() and flag.read_bytes()==b'registry-v1'
def digest(obj):
    return sha(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode())
def key(name,rev):
    require(type(name)==str and re.fullmatch('[A-Za-z0-9_-]{1,60}',name) and type(rev)==int and 0<rev<=999999,'BAD_ID')
    return name+'/'+str(rev)
def relative(n):
    require(type(n)==str and len(n)<180 and all(re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_.-]*',x)
        and not x.endswith('.') and not Path(x).is_reserved() for x in n.split('/')),'BAD_MEMBER')
    return n
def blob(h,b=None):
    require(re.fullmatch('[0-9a-f]{64}',h),'BAD_PIN')
    p=box.HOME/'objects'/h
    require(p.resolve()==p,'BLOB_LINK')
    if b is not None and not p.exists():
        p.parent.mkdir(exist_ok=True)
        with p.open('xb') as f:f.write(b)
    require(p.is_file() and p.stat().st_nlink==1 and p.stat().st_size<=16000000,'BLOB_PATH')
    data=p.read_bytes()
    require(sha(data)==h,'BLOB_HASH')
    return data
def put(c,kind,name,rev,meta,files):
    import autonomous as a
    k=key(name,rev)
    hashes={relative(n):sha(b) for n,b in files.items()}
    require(files and len({n.lower() for n in files})==len(files) and sum(map(len,files.values()))<=500000000,'SIZE_OR_CASE')
    obj=dict(meta,id=name,revision=rev,files=hashes,file_count=len(files))
    obj['fingerprint']=digest(obj)
    if c is not None:a.add(c,kind,k,obj)
    for n,b in files.items():
        require(0<len(b)<=16000000,'SIZE')
        archive_push.scan(b)
        blob(hashes[n],b)
    if c is None:
        with a.database(True) as conn:a.add(conn,kind,k,obj)
    return obj
def fetch(c,kind,name,rev,dest=None,verify=False):
    import autonomous as a
    d=a.get(c,kind,key(name,rev))
    require(digest({k:v for k,v in d.items() if k!='fingerprint'})==d['fingerprint'],'MANIFEST_HASH')
    if verify or dest:
        for n,h in d['files'].items():
            raw=blob(h)
            if dest:
                p=dest/relative(n)
                p.parent.mkdir(exist_ok=True,parents=True)
                with p.open('xb') as f:f.write(raw)
    return d
def summary(d):
    return {k:v for k,v in d.items() if k not in ('coverage','files','universe','origins')}
def dataset(c,name,rev,files,pins,source,adjustment,origin='unverified',calendar=None,extra=None):
    require(set(files)==set(pins) and all(sha(b)==pins[n] for n,b in files.items()),'HISTORY_HASH')
    dates={}; stats={}; total=0
    for n,b in files.items():
        require(re.fullmatch(r'[\w.-]+\.csv',n),'SYMBOL')
        it=csv.reader(io.StringIO(b.decode('utf-8-sig')))
        require([v.lower() for v in next(it)]==['date','open','high','low','close','volume'],'OHLCV_SCHEMA')
        days=[]; missing=0
        for r in it:
            require(len(r)==6 and (not days or days[-1]<r[0]) and datetime.date.fromisoformat(r[0]).isoformat()==r[0],'DATE_ORDER')
            days.append(r[0])
            missing+=sum(not x or not math.isfinite(float(x)) for x in r[1:])
        stats[n]=dict(start=days[0] if days else None,end=days[-1] if days else None,rows=len(days),missing_cells=missing)
        total+=len(days);dates[n]=set(days)
    sessions=dates[calendar] if calendar else set().union(*dates.values())
    for n,t in stats.items():
        absent=sorted(sessions-dates[n])
        t.update(missing_within_span=sum(t['start']<x<t['end'] for x in absent) if t['rows'] else 0,
                 absent_vs_calendar=len(absent),extra_sessions=len(dates[n]-sessions))
    return put(c,'dataset',name,rev,dict(source=source,adjustment=adjustment,origin=origin,
       original_frozen=origin=='original',reconstructed=origin=='candidate',verification='all_file_hashes_and_schema',
       historical_identity_verified=origin=='original',economic_validity='unknown',calendar=calendar or 'union',
       coverage=stats,universe=sorted(dates),start=min(x['start'] for x in stats.values() if x['rows']),
       end=max(x['end'] for x in stats.values() if x['rows']),rows=total,metadata=extra or {}),files)
def strategy(c,name,rev,files,entry,origins):
    require(entry in files and entry.endswith('.py') and all(Path(n).suffix in ('.py','.csv','.json','.txt') for n in files),'SOURCE')
    return put(c,'strategy',name,rev,dict(entry=entry,origins=origins,source_sha256=sha(files[entry]),
       dependency_sha256=digest({n:sha(b) for n,b in files.items() if n!=entry})),files)
def catalog_bytes(fid):
    item=cat.index().get(fid)
    require(item,'NOT_REGISTERED')
    b=cat.path(item['name']).read_bytes()
    require(sha(b)==item['sha256'],'CATALOG_CHANGED')
    return item,b
def import_file(p,c):
    files={}; origins={}
    for n,item in p['sources'].items():
        relative(n)
        require(len(files)<48,'IMPORT_LIMIT')
        meta,b=catalog_bytes(item['file_id'])
        member=item.get('member','')
        if member:
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                require(len(z.namelist())==len(set(z.namelist()))<=10000 and cat.allowed(z.getinfo(member)),'BAD_MEMBER')
                b=z.read(member)
        require(Path(member or meta['name']).suffix==Path(n).suffix,'TYPE_CHANGE')
        files[n]=b; origins[n]=dict(file_id=meta['file_id'],sha256=meta['sha256'],member=member)
        require(sum(map(len,files.values()))<=50000000,'IMPORT_SIZE')
    return strategy(c,p['strategy_id'],p['revision'],files,p['entry'],origins)
def import_data(p,c):
    meta,b=catalog_bytes(p['file_id'])
    prefix=p['prefix']
    require(not prefix or prefix.endswith('/') and relative(prefix[:-1]),'PREFIX')
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        require(len(z.namelist())==len(set(z.namelist()))<=10000 and cat.allowed(z.getinfo(p['hash_member'])),'ARCHIVE')
        pins=json.loads(z.read(p['hash_member']))
        require(type(pins)==dict and 0<len(pins)<=3000,'HASH_MAP')
        names=[z.getinfo(prefix+relative(n)) for n in pins]
        require(all(cat.allowed(i) for i in names) and sum(i.file_size for i in names)<=250000000,'IMPORT_SIZE')
        files={n:z.read(prefix+n) for n in pins}
    return dataset(c,p['dataset_id'],p['revision'],files,pins,dict(meta,prefix=prefix,hash_member=p['hash_member']),p['adjustment'])

# A large catalog can outlast the short cloud relay. No database write lock during parsing.
_imports={}
def enqueue_import(p):
    import autonomous as a
    k=key(p['dataset_id'],p['revision'])
    a.safe_text(p['adjustment'],160)
    with a.database() as c:
        record=c.execute("SELECT body FROM objects WHERE kind='dataset' AND id=?",(k,)).fetchone()
        if record:
            ds=json.loads(record[0])
            require(all(ds['source'].get(f)==p[f] for f in ('file_id','prefix','hash_member')) and
                    ds['adjustment']==p['adjustment'],'IMMUTABLE_CONFLICT')
            return dict(status='registered',**summary(ds))
    token=digest(p)
    if token in _imports:return dict(_imports[token])
    meta,b=catalog_bytes(p['file_id'])
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        require(cat.allowed(z.getinfo(p['hash_member'])),'HASH_MAP')
        if sum(i.file_size for i in z.infolist())<2000000:
            return summary(import_data(p,None))
    require(not any(x['status']=='pending' for x in _imports.values()),'IMPORT_BUSY')
    def run():
        try:
            import resources
            resources.admit(threading.Event(),extra=box.HOME)
            ds=import_data(p,None)
            _imports[token]=dict(status='registered',**summary(ds))
        except Exception as ex:
            reason=str(ex)
            _imports[token]=dict(status='failed',error=reason if re.fullmatch('[A-Z_]{3,60}',reason) else 'IMPORT_FAILED')
    _imports.clear()
    _imports[token]=dict(status='pending',operation=token,poll='Repeat identical import_dataset')
    threading.Thread(target=run,daemon=True,name='registry-import').start()
    return dict(_imports[token])
def page(rows,offset):
    require(type(offset)==int and 0<=offset<=len(rows),'OFFSET')
    end=min(len(rows),offset+20)
    return dict(rows=rows[offset:end],total=len(rows),next_offset=end if end<len(rows) else None)
def action(c,tool,p):
    off=p.get('offset',0)
    if tool=='register_plan':return register_plan(c,p)
    if tool=='list_plans':
        return page([summary(json.loads(x[0])) for x in c.execute("SELECT body FROM objects WHERE kind='plan' ORDER BY rowid DESC")],off)
    if tool=='read_dataset':
        d=fetch(c,'dataset',p['dataset_id'],p['revision'])
        h=d['files'].get(p['symbol']+'.csv')
        require(h,'SYMBOL')
        return dict(sha256=h,**cat.page(blob(h).decode('utf-8-sig'),off))
    if tool=='list_environments':return dict(rows=[dict(environment_id=box.image(),network=False,host_output=False)])
    if tool=='import_strategy':return summary(import_file(p,c))
    if tool=='inspect_plan':return summary(fetch(c,'plan',p['plan_id'],p['revision']))
    kind='dataset' if 'dataset' in tool or tool=='inspect_data_coverage' else 'strategy'
    if tool.startswith(('list_','search_')):
        rows=[summary(json.loads(x[0])) for x in c.execute('SELECT body FROM objects WHERE kind=? ORDER BY rowid DESC',(kind,))]
        return page([x for x in rows if p.get('keyword','').lower() in json.dumps(x).lower()],off)
    name=p[kind+'_id'];rev=p['revision']
    d=fetch(c,kind,name,rev,verify=tool.startswith('verify_'))
    if tool.startswith('verify_'):return dict(verified=True,checked=d['file_count'],**summary(d))
    if tool in ('read_strategy_source','diff_strategy'):
        n=p.get('member') or d['entry']
        text=blob(d['files'][n]).decode('utf-8-sig')
        if tool=='diff_strategy':
            old=fetch(c,kind,name,p['previous'])
            text=''.join(difflib.unified_diff(blob(old['files'][n]).decode('utf-8-sig').splitlines(True),text.splitlines(True)))
        return dict(**cat.page(text,off),member=n,sha256=d['files'][n])
    rows=[dict(member=n,sha256=h,origin=d.get('origins',{}).get(n),**d.get('coverage',{}).get(n,{}))
           for n,h in sorted(d['files'].items()) if not p.get('symbol') or n==p['symbol']+'.csv']
    info=summary(d)
    if 'rows' in info:info['row_count']=info.pop('rows')
    return dict(**info,**page(rows,off))
def bind(c,p,dest=None):
    require(bool(p.get('strategy_id'))==bool(p.get('strategy_revision')) and
            bool(p.get('plan_id'))==bool(p.get('plan_revision')),'INCOMPLETE_BINDING')
    require(p['environment_id']==box.image(),'ENVIRONMENT')
    ds=fetch(c,'dataset',p['dataset_id'],p['dataset_revision'],dest/'data' if dest else None,True)
    for k in ('start','end'):require(datetime.date.fromisoformat(p[k]).isoformat()==p[k],'DATE')
    require(ds['start']<=p['start']<=p['end']<=ds['end'] and type(p['capital']) in (int,float)
            and 0<p['capital']<=1e12,'RANGE')
    pins={'data':ds['fingerprint'],'environment':box.image()}
    if p.get('strategy_id'):
        st=fetch(c,'strategy',p['strategy_id'],p['strategy_revision'],dest/'strategy' if dest else None,True)
        pins['strategy']=st['fingerprint']
        if st.get('required_plans'):require(p.get('plan_id') in st['required_plans'],'PLAN_REQUIRED')
    if p.get('plan_id'):
        plan=fetch(c,'plan',p['plan_id'],p['plan_revision'],verify=True)
        require(all(p.get(k)==v for k,v in plan['settings'].items()) and plan['pins']==pins,'PLAN_MISMATCH')
        if plan.get('requires'):require(re.fullmatch('[a-f0-9]{32}',p.get('baseline_job_id','')),'BASELINE_REQUIRED')
        else:require(not p.get('baseline_job_id'),'UNEXPECTED_BASELINE')
        pins['plan']=plan['fingerprint']
    else:require(not p.get('baseline_job_id'),'PLAN_REQUIRED')
    return pins
def gate(c,p):
    import autonomous as a
    if not p.get('plan_id'):return
    plan=fetch(c,'plan',p['plan_id'],p['plan_revision'])
    prev=plan.get('requires')
    if prev:
        item=a.getrun(c,p['baseline_job_id'])
        spec=item['spec']
        require(item['status']=='completed' and spec.get('pins',{}).get('plan')==prev,'BASELINE_REQUIRED')
        result=json.loads(a.files(c,p['baseline_job_id'],item)['result.json'])
        require(result.get('baseline_match') is True,'BASELINE_MISMATCH')

def register_plan(c,p):
    """An opt-in consistency check. User-authored scripts cannot certify economic validity."""
    import autonomous as a,research_output as out
    draft=a.get(c,'draft',p['experiment_id'])
    require(draft.get('dataset_id') and not draft.get('plan_id'),'PLAN_TEMPLATE')
    code=a.code(c,p['experiment_id'],p['code_revision'])
    require(a.get(c,'valid',code['sha256']+'/'+box.image())['valid'],'VALIDATE_FIRST')
    pins=bind(c,draft)
    require(pins==draft['pins'] and sha(code['source'].encode())==code['sha256'],'PIN_CHANGED')
    previous=None
    if p.get('requires_plan'):
        prior=fetch(c,'plan',p['requires_plan'],p['requires_revision'])
        require(prior['pins']['data']==pins['data'] and prior['pins']['environment']==pins['environment'],'BASELINE_INPUTS')
        previous=prior['fingerprint']
    file,b=catalog_bytes(p['file_id'])
    expected={}
    require(0<len(p['members'])<=12,'REFERENCE_COUNT')
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        require(len(z.namelist())==len(set(z.namelist()))<=10000,'ARCHIVE')
        total=0
        for n,member in p['members'].items():
            require(out.name(n).endswith('.csv') and member.endswith('.csv') and cat.allowed(z.getinfo(member)),'REFERENCE_MEMBER')
            total+=z.getinfo(member).file_size
            require(total<=12000000,'REFERENCE_SIZE')
            ref=z.read(member)
            archive_push.scan(ref)
            expected[n]=out.canonical(ref)
    settings={k:draft.get(k,0 if k=='strategy_revision' else '') for k in ('dataset_id','dataset_revision','strategy_id','strategy_revision','start','end','capital','parameters','environment_id')}
    return summary(put(c,'plan',p['plan_id'],p['revision'],dict(settings=settings,pins=pins,expected=expected,
        requires=previous,reference=file,members=p['members'],trust='user_asserted_reference'),{'runner.py':code['source'].encode()}))
def static(src):
    checks={'future':r'\.shift\s*\(\s*-|center\s*=\s*True|\.bfill\(|lookahead',
      'timing':r'signal_date|trade_date','pit':r'point_in_time|asof|membership','adjustment':r'adjust|split|dividend',
      'survivorship':r'delist|surviv','oos':r'out_of_sample|walk_forward','fees':r'commission|slippage',
      'shares':r'floor|whole_shares','exposure':r'exposure|risk_budget','cash':r'cash_before|cash_after',
      'stop_gap':r'stop|gap','network':r'urlopen|requests\.|socket\.|download\(','process':r'os\.system|subprocess|eval\(|exec\('}
    return dict(method='lexical flags only; none proves causal or live validity',
        lines={k:[i for i,l in enumerate(src.splitlines(),1) if re.search(p,l,re.I)][:10] for k,p in checks.items()},
        deployment_allowed=False)
