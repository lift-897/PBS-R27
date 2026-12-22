"""Local visual handoff tests. No actual window, network, user models or printer."""
from pathlib import Path
from unittest.mock import patch
import importlib.util
import json
import os
import tempfile
import zipfile

os.environ["PBS_NO_STUDIO_OPEN"]="1"
os.environ["PBS_NO_UPDATE_CHECK"]="1"


def script(name):
    path=Path(__file__).parent/"pbs-r27"/"scripts"/(name+".py")
    spec=importlib.util.spec_from_file_location("test_"+name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def refused(fun,*args,**kw):
    try:
        fun(*args,**kw)
    except ValueError:
        return
    raise AssertionError("Unexpected success")


def test(root):
    base=root/"workspace"
    base.mkdir()
    os.environ["SWPRINT_DATA"]=str(base)
    cli=script("pbs")
    rpc=script("mcp_server")
    import importer
    import win32api
    import win32process

    def call(*args):
        return cli.main(cli.arguments(list(args)))

    def mcp(**args):
        rpc.validate(rpc.BY_NAME["pbs_guided"]["inputSchema"],args)
        return call(*rpc.command("pbs_guided",args))

    def read(path):
        return json.loads(path.read_text("utf8"))

    def report(folder,status,**extra):
        cli.write(folder/"status.json",dict(id=folder.name,status=status,**extra))

    approved=root/"专用模型"
    approved.mkdir()
    src=approved/"总装 1.zip"
    with zipfile.ZipFile(src,"w") as z:
        z.writestr("打印件.step","only metadata")
    bad=approved/"异常.zip"
    with zipfile.ZipFile(bad,"w") as z:
        z.writestr("../bad.step","not a model")
    refused(call,"guided","--sample","--id","0"*12)
    refused(call,"guided","--sample","--confirmed")
    refused(call,"guided","--id","../")
    refused(call,"guided",str(approved))
    refused(call,"guided",str(bad))
    with patch.object(importer,"MAX_BYTES",4):
        refused(call,"guided",str(src))
    # Must reject a stale exe even if the new scripts have been copied in.
    with patch.object(win32api,"GetFileVersionInfo",side_effect=[
            dict(FileVersionMS=7,FileVersionLS=3<<16),((0,1200),),"PBS R27"]):
        refused(cli.guided_desktop)
    this=dict(pid=os.getpid(),time=win32process.GetProcessTimes(win32api.GetCurrentProcess())["CreationTime"].timestamp())
    assert cli.guided_alive(this)
    assert not cli.guided_alive(dict(this,time=this["time"]-90))
    assert not cli.guided_alive(dict(this,pid=0))
    print("PASS local file constraints, stale desktop and process exit detection",flush=True)

    exe=cli.HOME/"PBS R27.exe"
    with patch.object(cli,"guided_desktop",return_value=exe),patch.object(cli.subprocess,"Popen") as launch:
        launch.return_value.pid=os.getpid()
        opening=call("guided","--sample")
        assert opening["status"]=="opening"
        key=opening["id"]
        folder=base/"ai-guided"/key
        request=read(folder/"request.json")
        assert request==dict(id=key,version=1,channel="cli",source=dict(sample=True))
        assert launch.call_args.args[0]==[str(exe),"--guided",key]
        assert launch.call_args.kwargs["shell"] is False
        assert launch.call_args.kwargs["env"]["SWPRINT_DATA"]==str(base)
        assert launch.call_args.kwargs["cwd"]==cli.HOME
        assert "PBS_MCP_BRIDGE" not in launch.call_args.kwargs["env"]
        assert call("guided","--id",key)["status"]=="opening"  # No status file during cold start.
        report(folder,"waiting",step="machine",message="等待选择机型")
        assert call("guided","--id",key)["step"]=="machine"
        report(folder,"running",step="analysis",selected=3,pieces=4)
        with patch.object(cli,"guided_alive",return_value=False):
            closed=call("guided","--id",key)
            assert closed["status"]=="closed" and closed["lastStatus"]=="running" and closed["selected"]==3
        with patch.object(cli,"MCP",True):
            refused(mcp,id=key)
            refused(mcp,path=str(src))
            cli.write(base/"ai-access.json",[str(approved)])
            opened=mcp(path=str(src))
            new=opened["id"]
            assert launch.call_args.args[0]==[str(exe),"--guided",new] and new!=key
            folder=base/"ai-guided"/new
            req=read(folder/"request.json")
            assert req==dict(id=new,version=1,channel="mcp",
                             source=dict(path=str(src),root=str(approved),sha256=cli.digest(src)))
            import engine
            from guided import Guided
            app=engine.Engine()
            app.wizard=Guided(base,new)
            assert mcp(id=new)["step"]=="device" and not app.p
            refused(Guided,base,new)  # No duplicate claims.
            with src.open("ab") as fp:
                fp.write(b"changed")
            try:
                app.action("wizardImport",dict(settings=dict(machine="H2S",nozzle=1,diameter=.4)))
            except ValueError as exc:
                assert "输入文件已改变" in str(exc),exc
            else:
                raise AssertionError("Modified model reached import")
            assert not app.p and not (base/"guided-machine.json").exists()
            app.wizard.close()
            assert mcp(id=new)["status"]=="closed"
            report(folder,"waiting",step="review",private="not for clients")
            assert "private" not in mcp(id=new)
            report(folder,"needs_input",message="待核实",warnings=["缺件"])
            assert mcp(id=new)["warnings"]==["缺件"]
            report(folder,"done",desktopJob="123-abc",output=str(root/"new.3mf"),files=1,plates=1,selected=3,
                   pieces=5,manual=1,holesEdited=4,cuts=2,warnings=["review"]*9,studioOpen=dict(status="requested"))
            result=mcp(id=new)
            assert result["desktopJob"]=="123-abc" and "job" not in result
            assert result["status"]=="done" and result["output"].endswith("new.3mf")
            assert result["warningCount"]==9 and len(result["warnings"])==6
            assert result["studioOpen"]["status"]=="requested" and result["cuts"]==2
            cli.write(base/"ai-access.json",[])
            refused(mcp,id=new)
            cli.write(base/"ai-access.json",[str(approved)])
            cli.write(folder/"request.json",dict(req,source=dict(sample=True)))
            refused(mcp,id=new)
        assert launch.call_count==2
        assert not (base/"ai-jobs").exists() and not (base/"preferences.json").exists()
        assert not (base/"ai-preflight").exists()
    print("PASS isolated sample and MCP handoff, read-only polling, output, warnings, tamper and revocation",flush=True)


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="pbs-guided-",dir=os.environ.get("PBS_TEST_ROOT") or Path.home()/"Documents") as tmp:
        test(Path(tmp).resolve())
