"""Avvia l'eseguibile, gli fa leggere tutto C: e controlla i risultati (solo lettura)."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

home = tempfile.mkdtemp()
p = subprocess.Popen([sys.argv[1], "--no-window", "--port", "18790"],
                     env=dict(os.environ, WINDISK_HOME=home))
token = ""


def call(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:18790" + path, headers={"X-Token": token},
                               data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(r, timeout=60) as f:
        return f.read().decode()


try:
    for _ in range(60):
        try:
            page = call("/")
            break
        except OSError:
            time.sleep(0.5)
    token = re.search(r'name="token" content="([^"]+)"', page).group(1)
    print(call("/api/drives"))
    t0 = time.time()
    call("/api/choose", {"drives": ["C:"]})
    while True:
        s = json.loads(call("/api/state"))
        sc = s["session"]["scan"]
        if sc["state"] != "running":
            break
        assert time.time() - t0 < 600, sc
        time.sleep(2)
    print(s["os"], sc, s["session"]["storages"], f"{time.time() - t0:.0f} s")
    assert sc["state"] == "done" and sc["files"] > 10000
    st = s["session"]["storages"][0]
    assert 0.5 < st["size"] / (st["total"] - st["free"]) < 1.5, "somma lontana dallo spazio occupato"
    progs = json.loads(call("/api/programs"))["programs"]
    print(len(progs), "programmi;", [(g["name"], g["path"], g["size"]) for g in progs[:5]])
    assert any(g["path"] for g in progs)
    for r in json.loads(call("/api/residues"))["residues"][:10]:
        print(r["kind"], r["path"], r["size"])
    names = {c["name"]: c for c in json.loads(call("/api/list?path=/C:"))["children"]}
    assert names["Windows"]["protection"] == "blocked" and names["Windows"]["size"] > 1 << 30
    call("/api/quit", {})
    p.wait(20)
finally:
    p.kill()
print("OK")
