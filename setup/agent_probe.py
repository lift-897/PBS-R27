"""Offline probe for the verified PBS 0.7 Windows runtime; no UI or printer."""
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

HOME = Path(sys.executable).resolve().parent.parent
SCRIPTS = HOME / "skills" / "pbs-r27" / "scripts"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
TOOLS = {"pbs_catalog", "pbs_run", "pbs_query", "pbs_gui"}
EXPECTED = dict(selected=2, pieces=3, plates=1)


def require(test, error):
    if not test:
        raise ValueError(error)


def check_plan(data):
    require(data.get("ok") is True and data.get("status") == "plan"
            and data.get("device") == "h2s" and data.get("diameter") == 0.4
            and all(data.get(k) == n for k, n in EXPECTED.items()), "sample failed")
    return {key: data[key] for key in EXPECTED}


def cli(opts, *args):
    p = subprocess.run([*PY, SCRIPTS / "pbs.py", *args], stdin=subprocess.DEVNULL,
                       timeout=180, **opts)
    require(p.returncode == 0, "CLI failed with exit " + str(p.returncode))
    data = json.loads(p.stdout)
    require(data.get("ok") is True, "CLI reported an error")
    return data


def mcp(opts):
    ids = itertools.count(1)
    with subprocess.Popen([*PY, SCRIPTS / "mcp_server.py"], stdin=subprocess.PIPE, **opts) as p:
        timer = threading.Timer(180, p.terminate)
        timer.start()

        def rpc(method, **params):
            req = dict(jsonrpc="2.0", method=method, params=params)
            if not method.startswith("notifications/"):
                req["id"] = next(ids)
            p.stdin.write(json.dumps(req) + "\n")
            p.stdin.flush()
            if "id" in req:
                msg = json.loads(p.stdout.readline())
                require(msg.get("id") == req["id"] and "result" in msg, method + " failed")
                return msg["result"]

        def tool(name, **arguments):
            msg = rpc("tools/call", name=name, arguments=arguments)
            require(not msg.get("isError"), name + " failed")
            data = json.loads(msg["content"][0]["text"])
            require(data.get("ok") is True, name + " returned an error")
            return data

        try:
            init = rpc("initialize", protocolVersion="2025-11-25", capabilities={},
                       clientInfo=dict(name="pbs-agent-probe", version="1"))
            require(init["serverInfo"]["name"] == "pbs-r27", "unexpected server")
            rpc("notifications/initialized")
            available = {t["name"] for t in rpc("tools/list")["tools"]}
            expected = set(TOOLS)
            if init["serverInfo"].get("version") in ("0.7.2", "0.7.3", "0.7.4"):
                expected.update({"pbs_statics", "pbs_path_review"})
            if init["serverInfo"].get("version") == "0.7.4":
                expected.add("pbs_guided")
            if init["serverInfo"].get("version") in ("0.7.3","0.7.4"):
                expected.update({"pbs_preflight", "pbs_update"})
            require(expected <= available, "missing tools")
            catalog = tool("pbs_catalog")
            require(catalog.get("models", 0) > 0 and "h2s" in catalog["devices"], "catalog failed")
            if "pbs_preflight" in expected:
                request = tool("pbs_preflight", sample=True, device="h2s", diameter=0.4, to="plan")
                require(request.get("approval") and request.get("update",{}).get("status")=="disabled", "preflight failed")
                require(tool("pbs_update", action="status").get("status")=="disabled", "offline check failed")
                data = tool("pbs_run", approval=request["approval"])
            else:
                data = tool("pbs_run", sample=True, device="h2s", diameter=0.4, to="plan", background=True)
            while data.get("status") == "running":
                time.sleep(0.5)
                data = tool("pbs_query", operation=data["operation"])
            return check_plan(data)
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.terminate()
            timer.cancel()


def probe(root, result):
    work = Path(root).resolve()
    opts = dict(env=dict(os.environ, PBS_NO_STUDIO_OPEN='1', PBS_NO_UPDATE_CHECK='1', SWPRINT_DATA=str(work), TMP=str(work), TEMP=str(work)),
                cwd=SCRIPTS, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        info = cli(opts, "doctor")
        result["doctor"] = info
        require(info.get("bridge") == 2 and info.get("models", 0) > 0, "unexpected CLI")
        result["sample"] = check_plan(cli(opts, "run", "--sample", "--device", "h2s",
                                          "--diameter", "0.4", "--to", "plan"))
        result["cli"] = True
    except Exception as exc:
        result["cliError"] = str(exc)[:160]
    try:
        result["sample"] = mcp(opts)
        result["mcp"] = True
    except Exception as exc:
        result["mcpError"] = str(exc)[:160]


if __name__ == "__main__":
    result = dict(ok=False, doctor={}, cli=False, mcp=False, sample={})
    try:
        with tempfile.TemporaryDirectory(prefix="pbs-agent-") as root:
            probe(root, result)
    except Exception as exc:
        result["error"] = str(exc)[:160]
    result["ok"] = result["cli"] or result["mcp"]
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    sys.exit(0 if result["ok"] else 1)
