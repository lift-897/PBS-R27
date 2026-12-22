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

os.environ["PBS_NO_STUDIO_OPEN"]="1"
os.environ["PBS_NO_UPDATE_CHECK"]="1"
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

    call("update","--action","prepare","--tag","v0.8.0","--sha256","a"*64,success=False)
    call("update","--action","configure","--enabled","off",success=False)
    call("update","--action","reveal",success=False)
    assert call("update")["status"]=="disabled"
    assert call("doctor")["outputs"] == ["project","stl"]
    for args in (("run","--sample","--to","print"), ("run","--sample","--gap","nan"),
                 ("run","--sample","--assembly","1"), ("show","../../task","parts")):
        call(*args,success=False)

    review=call("preflight","--sample","--device","h2s","--to","list")
    assert review["status"]=="needs_confirmation" and review["plan"]["device"]=="h2s"
    assert not (folder/"ai-jobs").exists()
    call("run","--approval",review["approval"],"--gap","30",success=False)
    seed=call("run","--approval",review["approval"])
    call("run","--approval",review["approval"],success=False)
    job = seed["job"]
    assert seed["strict_official"] is True and call("show",job,"settings")["settings"]["strict_official"] is True
    assert seed["releaseBlocked"] and seed["level"]=="project"
    call("statics",job,"--revision",seed["revision"],"--row","1",success=False)
    assert call("path-review",job,"--revision",seed["revision"])["status"]=="needs_input"
    selected = call("show",job,"parts","--filter","selected")
    assert selected["total"]==2 and all(not p["holes"] for p in selected["parts"])
    cmd = ("run","--job",job)
    plan = call(*cmd,"--infill","30","--mass","quick")
    assert (plan["pieces"],plan["plates"],plan["edited"])==(3,1,0)
    assert "total" not in plan["grams"] and plan["grams"]["net"]>0
    assert call("show", job,"parts","--limit","1","--offset","1")["parts"][0]["row"]==2
    assert call("show",job,"holes","--row","1","--limit","1")["holes"][0]["hole"]=="H001"
    assert call("show",job,"risks","--filter","flagged")["total"]==0
    assert plan["strict_official"] is True and call("show",job,"settings")["settings"]["machine"]=="H2S"
    call(*cmd,"--part","9:infill=30",success=False)
    call(*cmd,"--hole","1:H001:+0.8",success=False)
    call(*cmd,"--guard","1:machine_start_gcode",success=False)
    assert call("show",job)==plan
    call("path-review",job,"--revision",seed["revision"],success=False)
    call("path-review",job,"--revision",plan["revision"],"--confirmed",success=False)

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
    call(*cmd,"--revision",raw["revision"],"--strict-official","off","--to","list",success=False)
    assert call(*cmd,"--to","list")["selected"]==1
    # Handoff from a pre-policy desktop: the persisted task has no mode flag.
    older = json.loads(datafile.read_bytes())
    older["settings"].pop("strict_official")
    datafile.write_bytes(json.dumps(older).encode())
    old_index = json.loads((dest/"index.json").read_bytes())
    old_index["summary"].pop("strict_official")
    old_index["digest"] = hashlib.sha256(datafile.read_bytes()).hexdigest()
    (dest/"index.json").write_bytes(json.dumps(old_index).encode())
    assert call("show",job)["strict_official"] is False
    assert call(*cmd,"--to","list")["strict_official"] is False
    assert call(*cmd,"--strict-official","on","--to","list")["strict_official"] is True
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
    assert upright["strict_official"] is True
    check=("statics",plan["job"],"--revision",upright["revision"],"--row","1")
    call(*check,"--copy","2",success=False)
    preview=call(*check)
    assert {"-Z","+Z"}<=set(preview["available"]) and "cells" not in preview
    solve=(*check,"--mode","solve","--fixed=-Z","--load=+Z","--force","0","0","1","--e","2000","--nu","0")
    call(*solve,"--mesh-id","0"*64,success=False)
    result=call(*solve,"--mesh-id",preview["meshId"])
    assert "stressMap" not in result and "cells" not in result and result["units"]["stress"]=="MPa"
    assert abs(result["stress"]-1/81)<1e-6 and abs(result["travel"]-65/81/2000)<1e-8,result
    assert call("show",plan["job"])==upright
    print("PASS statics preview, stale mesh rejection, uniaxial stress/displacement, job unchanged",flush=True)
    risk=call("show",plan["job"],"risks")["risks"][0]
    assert not risk["selected"] and not risk["proposals"]
    assert risk["checks"]["placed"] and risk["checks"]["xy"] and risk["checks"]["z"] and risk["advisory"]
    assert "严格" in call(*cmd,"--guard","1:brim",success=False)["error"]
    call(*cmd,"--strict-official","off",success=False)
    call(*cmd,"--strict-official","off","--revision",plan["revision"],success=False)
    assert call("show",plan["job"])==upright
    compat=call(*cmd,"--strict-official","off","--revision",upright["revision"])
    assert compat["strict_official"] is False
    call(*check,success=False)
    risk=call("show",plan["job"],"risks")["risks"][0]
    assert not risk["selected"] and any(a["key"]=="brim" for a in risk["proposals"])
    proposal=call("preflight","--job",plan["job"],"--revision",compat["revision"],"--guard","1:brim","--open-studio","off")
    assert proposal["plan"]["changes"]["guardValues"][0]["key"]=="brim"
    guarded=call("run","--approval",proposal["approval"])
    assert guarded["guarded"]==1
    assert set(call("show",plan["job"],"plates")["plates"][0]["guard"])=={"brim_type","brim_width"}
    strict=call(*cmd,"--strict-official","on","--to","project")
    assert strict["strict_official"] is True and strict["status"]=="project" and "guarded" not in strict
    assert not call("show",plan["job"],"plates")["plates"][0].get("guard")
    xml=same_settings(strict["output"],"H2D",2,1)
    assert "brim_width" not in xml and "brim_type" not in xml
    print("PASS strict guard rejection, explicit mode switching, legacy jobs, no residual Brim",flush=True)
    assert hashlib.sha256(pillar.read_bytes()).digest()==before
    multi=source/"多实体打印件.stl"
    one=trimesh.creation.box([12,16,5])
    (one+one.copy().apply_translation([20,0,0])).export(multi)
    review=call("preflight",source,"--skip-failed","--open-studio","off")
    assert review["status"]=="needs_confirmation" and review["plan"]["skip_failed"] is True
    partial=call("run","--approval",review["approval"])
    assert partial["status"]=="project" and len(partial["skippedRows"])==1 and partial["pieces"]==1,partial
    assert partial["studioOpen"]["status"]=="skipped"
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
    original_fill=int(float(cfg["sparse_infill_density"].strip("%")))
    cfg["sparse_infill_density"]="27%" if original_fill!=27 else "28%"
    cfg["machine_start_gcode"]+="\\n; changed test preset"
    (folder/"H2D.json").write_text(json.dumps(cfg),"utf8")
    prefs=dict(custom={"H2D":"fixture"},studio="",out=str(folder/"blocked"))
    (folder/"preferences.json").write_text(json.dumps(prefs),"utf8")
    declined=call("preflight",pillar)
    assert declined["status"]=="needs_input" and "approval" not in declined and not declined["plan"]["templateVerified"]
    draft=call("preflight",pillar,"--to","plan")
    (folder/"preferences.json").write_text(json.dumps(dict(prefs,autoOpenStudio=False)),"utf8")
    call("run","--approval",draft["approval"],success=False)
    blocked=call("run",pillar,"--to","project")
    assert blocked["status"]=="needs_input" and blocked["preset"]=="blocked"
    assert blocked["strict_official"] and blocked["level"]=="geometry"
    assert call("show",blocked["job"],"settings")["profile"]["level"]=="geometry"
    assert call("show",blocked["job"],"parts")["parts"][0]["infill"]==original_fill
    assert not (folder/"blocked").exists() and "output" not in blocked
    preflight=call("path-review",blocked["job"],"--revision",blocked["revision"])
    assert preflight["status"]=="needs_input" and preflight["releaseBlocked"] and "plates" not in preflight
    assert call("show",blocked["job"])==blocked
    stl=call("run","--job",blocked["job"],"--to","stl")
    assert Path(stl["output"]).is_file() and stl["output"].endswith(".stl")
    print("PASS pending scope gate, native trust required, modified machine script limited to STL")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="pbs-skill-test-") as tmp:
        main(Path(tmp).resolve())
