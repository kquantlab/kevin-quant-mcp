import tempfile,threading,sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import v5_r2 as r
with tempfile.TemporaryDirectory() as td:
    root=Path(td).resolve()
    inputs=root/"inputs"
    refs,names=r.load(inputs)
    assert len(names)==702
    r.gate(refs,refs)
    for n in refs:
        try:r.gate(refs,{**refs,n:refs[n]+b'changed\n'})
        except ValueError as error:print(str(error))
        else:raise AssertionError
    if "probe" in sys.argv:
        try:r.container("probe",inputs,root/"probe_output",root/"log",r.box.image(),threading.Event())
        finally: print((root/"log").read_text()[-650:])
        assert "IMPORT_ONLY_OK" in (root/"log").read_text()
    r.ROOT=root/"test"
    r.box.HOME=root/"home"
    import autonomous as a
    a.DB=root/"test.db"
    a.setup()
    def call(t,**p):return a.action(t,p)
    assert call("verify_engine",engine=r.ENGINE)["verified"]==False
    assert call("inspect_engine",engine="V172A_A_BASE")["windows"][0]=="anchor"
    draft=dict(experiment_id="R_TEST_R2",engine=r.ENGINE,hypothesis="test",window=r.WINDOW,parameters={})
    for p in (dict(parameters={"capital":1}),dict(window="anchor")):
        try:call("create_experiment",**{**draft,**p})
        except ValueError:pass
        else:raise AssertionError
    assert call("create_experiment",**draft)["revision"]==0
    try:call("write_research_script",experiment_id="R_TEST_R2",base_revision=0,source="pass")
    except ValueError as e:assert str(e)=="FROZEN"
    else:raise AssertionError
    print("PASS private temp DB, input pins, baseline gates, immutable draft")

    # Archive fixtures only. No real job submission or strategy execution.
    import zipfile
    from unittest.mock import patch
    import hashlib
    import json
    import io
    a.HOME=root/"home"
    seen=[]
    def fake(mode,inputs,out,log,image,cancel):
        seen.append(mode)
        out.mkdir()
        log.write_text("fixture")
        with zipfile.ZipFile(r.S5/r.ARCHIVE) as z:
            for name in z.namelist():
                if name.startswith(mode+"/") and name.endswith((".json",".csv")):
                    (out/Path(name).name).write_bytes(z.read(name))
        if corrupt:(out/r.TRADES).write_bytes(b"bad")
    manifest=b"{}"
    r.put(r.ROOT/"prices/hashes.json",manifest)
    item=dict(ready=True,pin="test",image="test",price_manifest_sha256=r.sha(manifest))
    spec=dict(engine=r.ENGINE,sha256="test",revision=0)
    with patch.object(r,"container",fake),patch.object(r,"inspect",return_value=(item,refs)):
        corrupt=True
        try:r.run(root,spec,threading.Event())
        except ValueError as e:assert str(e)=="OFF_TRADES_MISMATCH"
        else:raise AssertionError
        assert seen==["off"]
        seen.clear()
        corrupt=False
        key="a"*32
        folder=a.job_dir(key)
        folder.mkdir(parents=True)
        result=r.run(folder,spec,threading.Event())
        assert seen==["off","r2"] and result["target_matched"]
        raw=a.encode(result)
        r.put(folder/"result.json",raw)
        files=a.files(None,key,dict(spec=spec,result_sha256=r.sha(raw)))
        print("PASS fixture gate and archive",len(files))
