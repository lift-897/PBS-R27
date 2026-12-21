"""Offline regression test. Run with PBS R27's runtime/python.exe -I -B -X utf8."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

APP = Path(sys.executable).resolve().parent.parent / "app"
SCRIPT = Path(__file__).resolve().parent / "pbs-r27" / "scripts" / "pbs.py"


def main(folder):
    def call(*args, success=True):
        p = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", SCRIPT, *args],
                           env=dict(os.environ, SWPRINT_DATA=str(folder)),
                           capture_output=True, encoding="utf8", timeout=180)
        data = json.loads(p.stdout)
        assert p.returncode == (0 if success else 2) and data["ok"] is success, (args, data)
        assert len(p.stdout.splitlines())==1
        return data

    def same_settings(path, machine, n, pieces):
        with zipfile.ZipFile(path) as z:
            cfg = json.loads(z.read("Metadata/project_settings.config"))
            ref = json.loads((APP / "templates" / (machine+".json")).read_text("utf-8-sig"))
            assert {k for k in ref.keys()|cfg.keys() if ref.get(k)!=cfg.get(k)} <= {
                "filament_map","filament_map_mode","filament_nozzle_map"}
            assert int(cfg["filament_map"][0])==n
            assert cfg["enable_prime_tower"]==ref["enable_prime_tower"]
            assert not any(x.endswith(".gcode") for x in z.namelist())
            assert len(ET.fromstring(z.read("3D/3dmodel.model")).findall("./{*}build/{*}item"))==pieces
            return z.read("Metadata/model_settings.config").decode("utf8")

    assert call("doctor")["outputs"] == ["project","stl"]
    for args in (("run","--sample","--to","print"), ("run","--sample","--gap","nan"),
                 ("run","--sample","--assembly","1"), ("show","../../task","parts")):
        call(*args,success=False)

    seed = call("run","--sample","--device","h2s","--to","list")
    job = seed["job"]
    selected = call("show",job,"parts","--filter","selected")
    assert selected["total"]==2 and all(not p["holes"] for p in selected["parts"])
    cmd = ("run","--job",job)
    plan = call(*cmd,"--infill","30","--mass","quick")
    assert (plan["pieces"],plan["plates"],plan["edited"])==(3,1,0)
    assert "total" not in plan["grams"] and plan["grams"]["net"]>0
    assert call("show", job,"parts","--limit","1","--offset","1")["parts"][0]["row"]==2
    assert call("show",job,"holes","--row","1","--limit","1")["holes"][0]["hole"]=="H001"
    assert call("show",job,"risks","--filter","flagged")["total"]==0
    assert call("show",job,"settings")["settings"]["machine"]=="H2S"
    call(*cmd,"--part","9:infill=30",success=False)
    call(*cmd,"--hole","1:H001:+0.8",success=False)
    call(*cmd,"--guard","1:machine_start_gcode",success=False)
    assert call("show",job)==plan

    output=folder/"汉字 输出 (1)"
    done=call(*cmd,"--part","1:down=-Z,infill=42","--hole","1:H001:+0.4",
              "--out",output,"--to","project")
    file=Path(done["output"])
    assert done["edited"]==1 and file.is_relative_to(output) and file.is_file()
    xml=same_settings(file,"H2S",1,3)
    assert 'value="42%"' in xml and 'value="30%"' in xml
    assert call("show",job,"holes","--row","1","--limit","1")["holes"][0]["delta"]==.4
    changed=call(*cmd,"--device","h2d-left","--part","2:qty=3","--hole","1:H001:reset","--to","project")
    assert changed["edited"]==0 and changed["pieces"]==4 and file.is_file()
    same_settings(changed["output"],"H2D",1,4)
    assert call("show",job,"parts","--row","2")["parts"][0]["qty_source"]=="用户"
    assert call("show",job,"plates","--row","1")["plates"][0]["down"]=="-Z"
    raw=call(*cmd,"--select","1","--to","stl")
    assert raw["output"].endswith(".stl") and list(Path(raw["output"]).parent.iterdir())==[Path(raw["output"])]
    # A changed GUI task must not silently receive row or hole choices.
    dest=folder/"ai-jobs"/job
    datafile=next((dest/"jobs").glob("*/job.json"))
    datafile.write_bytes(datafile.read_bytes()+b"\n")
    call("show",job,success=False)
    call(*cmd,"--part","1:infill=50",success=False)
    assert call(*cmd,"--to","list")["selected"]==1
    assert not (folder/"jobs").exists() and not (folder/"preferences.json").exists()
    print("PASS isolated history, compact queries, resumption, settings, editable 3MF, STL and stale input",flush=True)

    import trimesh
    source=folder/"test-parts"
    source.mkdir()
    pillar=source/"细高柱打印件.stl"
    trimesh.creation.box([9,9,65]).export(pillar)
    before=hashlib.sha256(pillar.read_bytes()).digest()
    plan=call("run",pillar)
    cmd=("run","--job",plan["job"])
    upright=call(*cmd,"--part","1:down=-Z")
    assert upright["risk"].get("high") or upright["risk"].get("medium")
    risk=call("show",plan["job"],"risks")["risks"][0]
    assert not risk["selected"] and any(a["key"]=="brim" for a in risk["proposals"])
    guarded=call(*cmd,"--guard","1:brim","--to","project")
    assert guarded["guarded"]==1
    assert set(call("show",plan["job"],"plates")["plates"][0]["guard"])=={"brim_type","brim_width"}
    assert hashlib.sha256(pillar.read_bytes()).digest()==before
    multi=source/"多实体打印件.stl"
    one=trimesh.creation.box([12,16,5])
    (one+one.copy().apply_translation([20,0,0])).export(multi)
    failure=call("run",multi,"--to","project")
    assert failure["status"]=="needs_input" and "output" not in failure
    assert call("show",failure["job"],"parts","--filter","failed")["total"]==1
    split=call("run","--job",failure["job"],"--recover","1:split")
    assert split["pieces"]==2 and split["status"]=="plan",split
    print("PASS selective Brim, source unchanged, failed part blocks delivery, multi-body recovery",flush=True)

    pack=folder/"包含待定款.zip"
    with zipfile.ZipFile(pack,"w") as z:
        z.writestr("test.SLDASM", b"filename-only fixture, never passed to SOLIDWORKS")
        z.write(pillar, "打印件.stl")
        z.write(pillar, "用途未知.stl")
    review=call("run",pack,"--to","project")
    assert review["status"]=="needs_input" and review["pending"]==1 and "output" not in review
    assert call("show",review["job"],"roots")["total"]==1
    assert call("show",review["job"],"parts","--filter","pending")["total"]==1
    call("run","--job",review["job"],"--assembly","1",success=False)
    partial=call("run","--job",review["job"],"--to","project","--selected-only")
    assert partial["selected"]==1 and partial["pending"]==1 and Path(partial["output"]).is_file()
    cfg=json.loads((APP / "templates/H2D.json").read_text("utf-8-sig"))
    cfg["machine_start_gcode"]+="\\n; changed test preset"
    (folder/"H2D.json").write_text(json.dumps(cfg),"utf8")
    prefs=dict(custom={"H2D":"fixture"},studio="",out=str(folder/"blocked"))
    (folder/"preferences.json").write_text(json.dumps(prefs),"utf8")
    blocked=call("run",pillar,"--to","project")
    assert blocked["status"]=="needs_input" and blocked["preset"]=="blocked"
    assert not (folder/"blocked").exists() and "output" not in blocked
    stl=call("run","--job",blocked["job"],"--to","stl")
    assert Path(stl["output"]).is_file() and stl["output"].endswith(".stl")
    print("PASS pending scope gate, native trust required, modified machine script limited to STL")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="pbs-skill-test-") as tmp:
        main(Path(tmp).resolve())
