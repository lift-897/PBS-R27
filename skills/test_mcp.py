"""Offline independent MCP/stdio client, GUI handoff and access policy tests.

Use the 0.7 Windows runtime. All model data and exports live in a scratch
directory. Set PBS_TEST_ROOT to choose the parent for that directory.
"""
from argparse import Namespace
from pathlib import Path
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE=Path(__file__).resolve().parent
MCP=HERE/"pbs-r27"/"scripts"/"mcp_server.py"
PREFIX="io.modelcontextprotocol/"


class Client:
    def __init__(self):
        self.server=subprocess.Popen([sys.executable,"-I","-B","-X","utf8",str(MCP)],
                                     stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                     text=True,encoding="utf8")
        self.seq=0
        self.meta={}

    def close(self):
        self.server.stdin.close()
        assert self.server.wait(timeout=35)==0

    def request(self,method,notify=False,error=None,**params):
        self.seq+=1
        data=dict(jsonrpc="2.0",method=method,params={**self.meta,**params})
        if not notify:
            data["id"]=self.seq
        self.server.stdin.write(json.dumps(data)+"\n")
        self.server.stdin.flush()
        if not notify:
            result=json.loads(self.server.stdout.readline())
            assert result["id"]==self.seq
            if error:
                assert result["error"]["code"]==error,result
            else:
                assert "result" in result,result
                return result["result"]

    def call(self,name,fail=False,**args):
        result=self.request("tools/call",name=name,arguments=args)
        assert result["isError"]==fail,result
        return json.loads(result["content"][0]["text"])

    def run(self,name="pbs_run",**args):
        result=self.call(name,**args)
        for _ in range(360):
            if result.get("status")!="running":
                return result
            time.sleep(.3)
            result=self.call("pbs_query",operation=result["operation"])
        raise TimeoutError("background job")


def device_matrix():
    # Inspect all options in the existing sandboxed engine, without depending on
    # the exact Bambu Studio presets on the computer running the test.
    spec=importlib.util.spec_from_file_location("pbs",MCP.with_name("pbs.py"))
    cli=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    assert len(cli.DEVICES)==20
    for device in cli.DEVICES:
        for d in (.2,.4,.6,.8):
            cfg=cli.catalog(Namespace(device=device,diameter=d))
            assert cfg["device"]==device and cfg["diameter"]==d
            assert cfg["level"] in {"geometry","project"} and cfg["releaseBlocked"]
            if cfg["level"]!="geometry":
                assert cfg["default"] in cfg["options"],cfg
    print("PASS 80 machine/tool/diameter combinations",flush=True)


def run(tmp):
    root=tmp/"isolated"
    models=tmp/"仅模型 (1)"
    models.mkdir()
    os.environ["SWPRINT_DATA"]=str(root)
    import engine
    app=engine.Engine()
    device_matrix()
    app.action("sample",{})
    app.persist()
    orig=app.task
    approval=app.p["key"]
    app.action("aiShare",dict(key=approval))
    ident=app.tool_result["id"]
    assert app.state()["ai"]["jobs"][0]["id"]==ident
    src=models/"中文装配.zip"
    shutil.copyfile(engine.ROOT/"sample.zip",src)
    client=Client()
    try:
        client.request("tools/list",error=-32602)
        info=client.request("initialize",protocolVersion="2025-11-25",capabilities={},
                            clientInfo=dict(name="PBS-ClientTest",version="1"))
        assert info["protocolVersion"]=="2025-11-25"
        client.request("notifications/initialized",notify=True)
        tools=client.request("tools/list")["tools"]
        assert {t["name"] for t in tools}=={"pbs_catalog","pbs_query","pbs_run","pbs_gui","pbs_statics","pbs_path_review"}
        devices=client.call("pbs_catalog")
        assert devices["strict_official_default"] is True
        strict=client.call("pbs_catalog",device="h2d-right",strict_official=True)
        compat=client.call("pbs_catalog",device="h2d-right",strict_official=False)
        assert strict["strict_official"] is True and compat["strict_official"] is False
        assert strict["default"] in strict["options"] and set(strict["options"]) <= set(compat["options"])
        client.request("tools/call",error=-32602,name="pbs_run",arguments={"sample":True,"strict_official":"false"})
        assert devices["models"]==16 and len(devices["devices"])==20 and devices["diameters"]==[.2,.4,.6,.8]
        client.request("tools/call",error=-32602,name="pbs_run",arguments={"sample":True,"to":"print"})
        client.request("tools/call",error=-32602,name="pbs_run",arguments={"sample":True,"confirmed":True})
        client.request("tools/call",error=-32602,name="pbs_run",arguments={"job":"../../etc"})
        client.call("pbs_run",fail=True,path=str(src),to="list")
        client.call("pbs_run",fail=True,sample=True,to="project",out=str(models))
        app.action("aiAllow",dict(path=str(models)))
        assert app.state()["ai"]["roots"]==[str(models)]
        denied=[str(engine.ROOT/"sample.zip"),str(models/"../example.step"),str(models/"a:bad"),
                str(models/"notes.txt"),str(models/"unknown.exe"),r"\\invalid\example\bad.zip","--help"]
        for path in denied:
            client.call("pbs_run",fail=True,path=path,to="list")
        listing=client.run(path=str(src),device="a1-mini",diameter=.4,to="list")
        assert listing["status"]=="list" and listing["pieces"]==3,listing
        assert listing["strict_official"] is True
        query_plan=dict(job=listing["job"],revision=listing["revision"])
        assert client.run("pbs_path_review",**query_plan)["status"]=="needs_input"
        client.request("tools/call",error=-32602,name="pbs_path_review",arguments=dict(query_plan,confirmed=True))
        client.request("tools/call",error=-32602,name="pbs_path_review",arguments=dict(query_plan,out=str(models)))
        specific=client.call("pbs_catalog",device="a1-mini",diameter=.4)
        assert specific["limits"][1:]==[180,180,180],specific
        changed=client.run(job=listing["job"],revision=listing["revision"],strict_official=False,to="list")
        assert changed["strict_official"] is False
        next_step=client.run(job=listing["job"],revision=changed["revision"],to="list")
        assert next_step["status"]=="list" and next_step["strict_official"] is False
        next_step=client.run(job=listing["job"],revision=next_step["revision"],strict_official=True,to="list")
        assert next_step["strict_official"] is True
        assert client.call("pbs_query",job=listing["job"],detail="settings")["settings"]["strict_official"] is True
        client.call("pbs_run",fail=True,job=listing["job"],revision=listing["revision"],to="list")
        jobfile=next((root/"ai-jobs"/listing["job"]/"jobs").glob("*/job.json"))
        jobfile.write_bytes(jobfile.read_bytes()+b"\n")
        stale=client.call("pbs_query",job=listing["job"])
        assert stale["status"]=="needs_input" and stale["revision"]==next_step["revision"]
        client.call("pbs_run",fail=True,job=listing["job"],revision=stale["revision"],to="list",part=["1:qty=2"])
        assert client.run(job=listing["job"],revision=stale["revision"],to="list")["pieces"]==3
        import trimesh
        beam=models/"梁打印件.stl"
        trimesh.creation.box([40,10,10]).export(beam)
        job=client.run(path=str(beam),device="h2s")
        query=dict(job=job["job"],revision=job["revision"],row=1,copy=1)
        preview=client.run("pbs_statics",**query,mode="preview",background=True)
        assert {"-X","+X"}<=set(preview["available"]) and "cells" not in preview
        load=dict(mode="solve",mesh_id=preview["meshId"],fixed="-X",load="+X",e=2000,nu=.3)
        client.request("tools/call",error=-32602,name="pbs_statics",arguments=dict(query,**load,force=[0,1]))
        result=client.run("pbs_statics",**query,**load,force=[0,0,-1],background=True)
        assert result["stress"]>0 and result["travel"]>0 and abs(result["reaction"][2]-1)<1e-5
        assert not {"cells","faces","stressMap","displacementMap"}.intersection(result)
        assert client.call("pbs_query",job=job["job"])==job
        app.action("aiRemove",dict(path=str(models)))
        client.call("pbs_statics",fail=True,**query)
        client.call("pbs_path_review",fail=True,job=job["job"],revision=job["revision"])
        client.call("pbs_query",fail=True,job=listing["job"])
        client.call("pbs_run",fail=True,path=str(src),to="list")
        print("PASS legacy handshake, 6 schemas, authorized area, revision and revocation",flush=True)

        origin=client.call("pbs_query",job=ident)
        assert origin["status"]=="shared" and origin["strict_official"] is True
        updated=client.run(job=ident,revision=origin["revision"],part=["1:infill=39"],background=True,
                           device="h2s",to="project")
        assert updated["status"]=="project" and updated["plates"]==1,updated
        assert Path(updated["output"]).is_relative_to(root/"ai-exports")
        if os.environ.get("PBS_TEST_STUDIO"):
            screened=client.run("pbs_path_review",job=ident,revision=updated["revision"],background=True)
            assert screened["status"]=="reviewed" and screened["releaseBlocked"],screened
            assert len(screened["plates"])==1 and screened["plates"][0]["layers"]>0
            assert screened["totalCandidates"]==screened["plates"][0]["travel"]["candidates"]
            assert not list(root.rglob("*.gcode.3mf")) and not list(root.rglob("*.gcode"))
            assert "output" not in screened and "files" not in screened
            assert client.call("pbs_query",job=ident)==updated
            print("PASS temporary Studio review via MCP with no operator confirmation or printable output",flush=True)
        with zipfile.ZipFile(updated["output"]) as z:
            assert not any(f.endswith(".gcode") for f in z.namelist())
        assert app.p["parts"][0]["infill"]!=39
        app.action("aiOpen",dict(id=ident))
        assert app.task!=orig and app.p["parts"][0]["infill"]==39
        assert app.p["settings"]["machine"]=="H2S" and not app.items
        assert app.p["settings"]["strict_official"] is True
        assert all(Path(p["path"]).is_relative_to(app.task) for p in app.p["parts"] if p.get("path"))
        app.action("plan",{})
        assert app.items and len(app.items)==1
        print("PASS GUI -> MCP background 3MF -> GUI, isolated task IDs and fresh layout",flush=True)
    finally:
        client.close()
    client=Client()
    try:
        client.meta={"_meta":{PREFIX+"protocolVersion":"2099-01-01",PREFIX+"clientCapabilities":{}}}
        client.request("server/discover",error=-32022)
        client.meta["_meta"][PREFIX+"protocolVersion"]="2026-07-28"
        result=client.request("server/discover")
        assert result["resultType"]=="complete" and PREFIX+"serverInfo" in result["_meta"]
        assert client.request("tools/list")["tools"]==tools
        assert client.call("pbs_query",job=ident)["revision"]==updated["revision"]
        assert client.call("pbs_catalog",device="x1c",diameter=.6)["machine"]=="X1 Carbon"
        print("PASS 2026-07-28 server/discover and restart",flush=True)
    finally:
        client.close()


if __name__=="__main__":
    parent=os.environ.get("PBS_TEST_ROOT") or Path.home()/"Documents"
    with tempfile.TemporaryDirectory(prefix="ai-smoke-",dir=parent) as t:
        run(Path(t).resolve())
