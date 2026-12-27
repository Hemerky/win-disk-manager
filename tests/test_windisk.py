"""Test di Win Disk Manager. I dischi C: e D: sono cartelle temporanee; su
Windows si provano anche unità, registro, Cestino e copia veri."""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from windisk import cleanup, winfs                              # noqa: E402
from windisk.config import Config                               # noqa: E402
from windisk.rules import Rules, valid_name                     # noqa: E402
from windisk.server import App, serve                           # noqa: E402
from windisk.session import Session                             # noqa: E402
from windisk.tree import Tree, Walker                           # noqa: E402

NT = os.name == "nt"
OLD = time.time() - 60 * 86400
MB = 1 << 20


def put(root, rel, data=b"x", mtime=None):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def link_dir(link, target):
    link.parent.mkdir(parents=True, exist_ok=True)
    if NT:      # le junction non richiedono permessi speciali
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True,
                       capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def disks(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    c, d = base / "c", base / "d"
    d.mkdir()
    put(c, "Windows/System32/kernel32.dll", b"k" * 100)
    u = c / "Users" / "Mario"
    put(u, "Documents/tesi.docx", b"t" * 5000)
    put(u, "Documents/foto/a.jpg", b"a" * 3000)
    put(u, "Downloads/setup.exe", b"s" * (2 * MB), OLD)
    put(u, "Downloads/nuovo.exe", b"n" * (2 * MB))
    temp = u / "AppData/Local/Temp"
    old = put(temp, "vecchio/log.txt", b"l" * (2 * MB), OLD)
    os.utime(old.parent, (OLD, OLD))
    put(temp, "adesso.tmp", b"z" * MB)
    put(u, "AppData/Local/Google/Chrome/User Data/Default/Cache/f_1", b"c" * (3 * MB))
    put(c, "Program Files/App/app.exe", b"p" * 1000)
    apps = c / "Program Files (x86)/Steam/steamapps"
    put(apps, "libraryfolders.vdf", b'"libraryfolders" { }')
    put(apps, "appmanifest_10.acf", b'"AppState" { "name" "Portal" "installdir" "Portal" "SizeOnDisk" "9" }')
    put(apps, "common/Portal/hl2.exe", b"g" * 7000)
    put(apps, "shadercache/10/x.bin", b"g" * 500)
    monkeypatch.setitem(winfs.ROOTS, "C:", str(c))
    monkeypatch.setitem(winfs.ROOTS, "D:", str(d))
    monkeypatch.setenv("WINDISK_HOME", str(base / "home"))
    yield c, d
    winfs.ROOTS.clear()


@pytest.fixture
def ses(disks):
    cfg = Config()
    cfg["drives"] = ["C:", "D:"]
    s = Session(cfg)
    s.scanner.join(30)
    assert s.scanner.state == "done", s.scanner.fatal
    return s


def run(s, action, paths, typed="", **kw):
    plan = s.ops.prepare(action, paths, **kw)
    assert not plan["blocked"], plan["problems"]
    job = s.ops.execute(plan["id"], typed, permanent=True)
    while job.finished is None:
        time.sleep(0.01)
    assert not job.error, job.error
    return job


DOCS = "/C:/Users/Mario/Documents"


# ------------------------------------------------------------ percorsi e regole

def test_paths():
    n = winfs.normpath
    assert n("c:\\Users\\Mario\\") == "/C:/Users/Mario"
    assert n("/C:/a/../../..") == "/"
    assert n("/C:/Users/../Windows") == "/C:/Windows"
    assert winfs.show("/C:") == "C:\\" and winfs.show("/C:/a/b") == "C:\\a\\b"


def test_names():
    for bad in ("", "..", "a/b", "a\\b", "a:b", "x?", "CON", "nul.txt", "a.", "a ", " a", "x" * 256):
        assert valid_name(bad), bad
    for good in ("a", ".gitignore", "console.txt", "è 日本", "x" * 255):
        assert valid_name(good) is None, good


def test_rules(disks):
    r = Rules(winfs.places(), {"/D:/Giochi/Portal": "Portal"})
    level = lambda p: r.check(p)["level"]                       # noqa: E731
    for p in ("/", "/C:", "/D:", "/C:/Windows", "/c:/WINDOWS/system32/x.dll", "/C:/Program Files",
              "/C:/Program Files/WindowsApps/x", "/C:/Program Files/Windows Defender", "/C:/Users",
              "/C:/Users/Mario", "/C:/Users/Altro", "/C:/Users/Mario/AppData/Local", DOCS,
              "/C:/Users/Mario/NTUSER.DAT", "/C:/Users/Mario/AppData/Local/Temp", "/C:/Windows/Temp",
              "/C:/pagefile.sys", "/D:/$RECYCLE.BIN/x", "/C:/Windows.old", "/C:/ProgramData/Microsoft/x"):
        assert level(p) == "blocked", p
    for p in ("/C:/Program Files/App", "/C:/ProgramData/App", "/C:/Users/Mario/AppData/Roaming/App",
              "/C:/Users/Altro/AppData/Local/x", "/D:/Giochi", "/D:/giochi/portal/hl2.exe",
              "/C:/Users/Mario/OneDrive/x"):
        assert level(p) == "warn", p
    for p in (DOCS + "/x", "/D:/Film", "/C:/Users/Mario/AppData/Local/Temp/x", "/C:/Windows/Temp/x"):
        assert level(p) == "ok", p


# ------------------------------------------------------------ lettura

def test_scan_and_listing(ses):
    l = ses.listing("/")
    assert [k["name"] for k in l["children"]] == ["C:", "D:"]
    d = {k["name"]: k for k in ses.listing(DOCS)["children"]}
    assert d["tesi.docx"]["size"] == 5000 and d["foto"]["size"] == 3000 and d["foto"]["files"] == 1
    assert ses.tree.get(DOCS.upper()).size == 8000              # maiuscole indifferenti
    assert ses.listing("/C:/nonesiste")["exists"] is False


def test_links_not_followed(disks):
    c, d = disks
    put(d, "grande/x", b"x" * 9999)
    link_dir(c / "Users/Mario/Documents/link", d / "grande")
    w = Walker()
    n = w.run([DOCS])[DOCS]
    assert n.size == 8000 and w.links == 1


def test_cache_roundtrip(ses, tmp_path):
    p = str(tmp_path / "t.json")
    ses.tree.save(p)
    t = Tree.load(p)
    assert (t.root.size, t.root.nfiles, t.root.ndirs) == \
        (ses.tree.root.size, ses.tree.root.nfiles, ses.tree.root.ndirs)
    (tmp_path / "t.json").write_text("{rotto")
    assert Tree.load(p) is None


def test_exclude(disks):
    w = Walker(exclude=["C:\\Users\\*\\Documents"])
    root = w.run(["/C:/Users"])["/C:/Users"]
    assert root.kids["Mario"].kids["Documents"].excluded


def test_sparse_files(disks, other_disk, monkeypatch):
    """Un disco virtuale pesa quanto occupa; per copie e doppioni conta quanto dichiara."""
    c, _ = disks
    monkeypatch.setattr(winfs, "allocated", lambda p, size: MB if p.endswith(".img") else size)
    for name in ("a", "b"):
        with open(put(c, f"VM/{name}.img", b""), "wb") as f:
            f.truncate(60 * MB)
    cfg = Config()
    cfg["drives"] = ["C:", "D:"]
    s = Session(cfg)
    s.scanner.join(30)
    assert s.tree.get("/C:/VM").size == 2 * MB
    kids = s.listing("/C:/VM")["children"]
    assert [(k["size"], k["declared"]) for k in kids] == [(MB, 60 * MB)] * 2
    assert {f["size"] for f in s.big_files() if f["path"].startswith("/C:/VM/")} == {MB}
    dup = [r for r in s.residues if r["kind"] == "duplicate"]
    assert len(dup) == 1 and dup[0]["size"] == MB               # si libera solo lo spazio vero
    plan = s.ops.prepare("delete", ["/C:/VM"])
    assert plan["total_size"] == 2 * MB and not plan["changed"]
    usage = type("U", (), {"free": 100 * MB, "total": 200 * MB})
    monkeypatch.setattr("windisk.ops.shutil.disk_usage", lambda p: usage)
    assert s.ops.prepare("move", ["/C:/VM"], dest="/D:")["blocked"]       # servono 120 MB
    usage.free = 130 * MB
    assert run(s, "move", ["/C:/VM"], dest="/D:").results[0]["ok"]
    assert s.tree.get("/D:/VM").size == 2 * MB


# ------------------------------------------------------------ programmi e pulizia

def test_programs(ses):
    g = next(p for p in ses.programs()["programs"] if p["name"] == "Portal")
    assert g["source"] == "Steam" and g["size"] == 7000 and g["extra_size"] == 500
    assert ses.rules.check(g["path"])["level"] == "warn"


def test_cleanup(ses, disks, monkeypatch):
    c, d = disks
    by = {r["kind"]: r for r in ses.residues}
    assert by["temp"]["size"] == 2 * MB                         # solo il vecchio
    assert by["cache"]["size"] == 3 * MB
    assert [r["name"] for r in ses.residues if r["kind"] == "installer"] == ["setup.exe"]

    job = run(ses, "delete", [by["temp"]["path"]], contents=True)
    assert job.results[0]["ok"]
    temp = c / "Users/Mario/AppData/Local/Temp"
    assert sorted(os.listdir(temp)) == ["adesso.tmp"]
    assert "temp" not in {r["kind"] for r in ses.residues}
    with pytest.raises(ValueError):                             # non vale per cartelle qualsiasi
        ses.ops.prepare("delete", [DOCS], contents=True)


def test_duplicates(ses, disks, monkeypatch):
    c, d = disks
    monkeypatch.setattr("windisk.tree.BIG_FILE", 1000)
    a = put(d, "a/film.mkv", b"f" * 4000, OLD)
    put(d, "b/film copia.mkv", b"f" * 4000)
    put(d, "b/altro.mkv", b"g" * 4000)
    os.link(a, d / "a" / "stesso.mkv")                          # hard link: non è un doppione
    ses.refresh_path("/D:")
    dup = [r for r in ses.residues if r["kind"] == "duplicate"]
    assert [r["path"] for r in dup] == ["/D:/b/film copia.mkv"]
    assert dup[0]["same_as"] in ("/D:/a/film.mkv", "/D:/a/stesso.mkv")
    assert cleanup.duplicates(ses.tree, ses.rules) == dup


# ------------------------------------------------------------ operazioni

def test_delete(ses, disks):
    c, _ = disks
    ro = c / "Users/Mario/Documents/foto/a.jpg"
    os.chmod(ro, 0o444)                                         # sola lettura
    assert run(ses, "delete", [DOCS + "/foto"]).results[0]["ok"]
    assert not ro.parent.exists()
    assert ses.tree.get(DOCS).size == 5000


def test_delete_never_enters_links(ses, disks):
    c, d = disks
    keep = put(d, "importante/x", b"x")
    link_dir(c / "Users/Mario/Documents/foto/link", d / "importante")
    assert run(ses, "delete", [DOCS + "/foto"]).results[0]["ok"]
    assert keep.exists()


def test_path_through_link_uses_real_rules(ses, disks):
    c, d = disks
    link_dir(d / "scorciatoia", c / "Windows")
    plan = ses.ops.prepare("delete", ["/D:/scorciatoia/System32"])
    assert plan["blocked"] and plan["items"][0]["path"] == "/C:/Windows/System32"
    plan = ses.ops.prepare("move", [DOCS + "/foto"], dest="D:\\scorciatoia")
    assert plan["blocked"]


def test_protected(ses):
    for p in ("/C:/Windows", "/C:", "/C:/Users/Mario"):
        plan = ses.ops.prepare("delete", [p])
        assert plan["blocked"]
        with pytest.raises(ValueError):
            ses.ops.execute(plan["id"])
    plan = ses.ops.prepare("delete", ["/C:/Program Files/App"])
    assert plan["needs_typed_confirm"]
    with pytest.raises(ValueError):
        ses.ops.execute(plan["id"], "si")


def test_changed_after_confirm(ses, disks):
    c, _ = disks
    plan = ses.ops.prepare("delete", [DOCS + "/tesi.docx"])
    f = put(c, "Users/Mario/Documents/tesi.docx", b"nuova versione")
    job = ses.ops.execute(plan["id"], permanent=True)
    while job.finished is None:
        time.sleep(0.01)
    assert not job.results[0]["ok"] and f.exists()


def test_rename(ses, disks):
    c, _ = disks
    assert run(ses, "rename", [DOCS + "/foto"], new_name="Foto").results[0]["ok"]   # solo maiuscole
    assert "Foto" in os.listdir(c / "Users/Mario/Documents")
    assert ses.ops.prepare("rename", [DOCS + "/Foto"], new_name="tesi.docx")["blocked"]
    with pytest.raises(ValueError):
        ses.ops.prepare("rename", [DOCS + "/Foto"], new_name="a\\b")


def test_move_same_disk(ses, disks):
    c, _ = disks
    assert run(ses, "move", [DOCS + "/foto"], dest="C:\\Users\\Mario\\Downloads").results[0]["ok"]
    assert (c / "Users/Mario/Downloads/foto/a.jpg").exists()
    assert ses.tree.get("/C:/Users/Mario/Downloads/foto").size == 3000
    assert ses.ops.prepare("move", ["/C:/Users/Mario/Downloads/foto"],
                           dest="/C:/Users/Mario/Downloads/foto")["blocked"]


@pytest.fixture
def other_disk(monkeypatch):
    """C: e D: di prova stanno sullo stesso disco: si simula l'errore di Windows."""
    real_rename = winfs.rename

    def rename(a, b):
        if winfs.drive_of(a) != winfs.drive_of(b):
            raise OSError(18, "cross-device")
        real_rename(a, b)
    monkeypatch.setattr(winfs, "rename", rename)


def test_move_across(ses, disks, other_disk):
    c, d = disks
    put(c, "Users/Mario/Documents/foto/vuoto.txt", b"")
    (c / "Users/Mario/Documents/foto/sub").mkdir()
    job = run(ses, "move", [DOCS + "/foto"], dest="D:\\")
    assert job.results[0]["ok"], job.results
    assert not (c / "Users/Mario/Documents/foto").exists()
    assert os.listdir(d) == ["foto"]
    assert (d / "foto/a.jpg").read_bytes() == b"a" * 3000 and (d / "foto/sub").is_dir()
    assert ses.tree.get("/D:/foto").size == 3000


def test_move_across_failure_keeps_original(ses, disks, other_disk, monkeypatch):
    c, d = disks
    put(c, "Users/Mario/Documents/foto/b.jpg", b"b" * 100)
    calls = []
    copy = winfs.copy_file

    def fail(*a):
        calls.append(a)
        if len(calls) == 2:
            raise OSError(28, "disco pieno")
        copy(*a)
    monkeypatch.setattr(winfs, "copy_file", fail)
    job = run(ses, "move", [DOCS + "/foto"], dest="/D:")
    assert not job.results[0]["ok"] and "intatto" in job.results[0]["error"]
    assert len(os.listdir(c / "Users/Mario/Documents/foto")) == 2 and os.listdir(d) == []


def test_move_across_keeps_late_files(ses, disks, other_disk, monkeypatch):
    """Un file arrivato nell'originale durante la copia non va perso."""
    c, d = disks
    late = c / "Users/Mario/Documents/foto/tardi.txt"
    copy = winfs.copy_file

    def slow(*a):
        copy(*a)
        late.write_bytes(b"nuovo")
    monkeypatch.setattr(winfs, "copy_file", slow)
    job = run(ses, "move", [DOCS + "/foto"], dest="/D:")
    assert not job.results[0]["ok"] and late.exists()


def test_move_across_refuses_links(ses, disks, other_disk):
    c, d = disks
    link_dir(c / "Users/Mario/Documents/foto/link", c / "Windows")
    assert ses.ops.prepare("move", [DOCS + "/foto"], dest="/D:")["blocked"]


# ------------------------------------------------------------ server

def test_server(disks):
    app = App(Config())
    assert app.session is None                                  # primo avvio
    httpd = serve(app, 18775)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path, body=None, **headers):
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers,
                                   data=None if body is None else json.dumps(body).encode())
        try:
            with op.open(r, timeout=10) as f:
                return f.status, f.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    try:
        assert app.token.encode() in call("/")[1]
        assert call("/api/state")[0] == 403
        assert call("/api/state", **{"X-Token": app.token, "Host": "evil.example"})[0] == 403
        assert call("/../config.py")[0] == 404
        tok = {"X-Token": app.token}
        assert call("/api/choose", {"drives": []}, **tok)[0] == 400
        assert call("/api/choose", {"drives": ["C:"]}, **tok)[0] == 200
        app.session.scanner.join(30)
        st = json.loads(call("/api/state", **tok)[1])
        assert st["session"]["has_data"] and st["session"]["scan"]["state"] == "done"
    finally:
        httpd.shutdown()
        httpd.server_close()


# ------------------------------------------------------------ Windows vero

@pytest.mark.skipif(not NT, reason="solo su Windows")
class TestWindows:
    @pytest.fixture(autouse=True)
    def real_disks(self, monkeypatch, tmp_path):
        monkeypatch.setattr(winfs, "ROOTS", {})
        monkeypatch.setenv("WINDISK_HOME", str(tmp_path / "home"))

    def test_drives_and_places(self):
        assert "C:" in [d.letter for d in winfs.drives()]
        p = winfs.places()
        assert p.windows.casefold() == "/c:/windows"
        assert "~" not in p.temp and winfs.stat(p.temp).is_dir
        assert Rules(p).check(winfs.virtual(os.environ["SystemRoot"]))["level"] == "blocked"

    def test_registry(self):
        from windisk import programs
        found = programs.collect(winfs.places(), Tree())
        assert found and all(p["name"] for p in found)

    def test_recycle(self, tmp_path):
        f = put(tmp_path, "nel cestino è.txt", b"x")
        v = winfs.canonical(winfs.virtual(str(f)))
        assert winfs.can_recycle(v)
        winfs.recycle(v)
        assert not f.exists()
        with pytest.raises(OSError):
            winfs.recycle(v + "x" * 300)

    def test_long_path_and_copy(self, tmp_path):
        base = winfs.canonical(winfs.virtual(str(tmp_path)))
        p = base
        for _ in range(8):
            p += "/" + "cartella" * 6
            winfs.mkdir(p)
        with open(winfs.real(p + "/a.txt"), "wb") as f:
            f.write(b"y" * 100000)
        seen = []
        winfs.copy_file(p + "/a.txt", p + "/b.txt", threading.Event(), seen.append)
        assert winfs.stat(p + "/b.txt").size == 100000 and seen[-1] == 100000
        with pytest.raises(OSError):                            # mai sovrascrivere
            winfs.copy_file(p + "/a.txt", p + "/b.txt", threading.Event(), seen.append)
        w = Walker()
        assert w.run([base])[base].size == 200000 and not w.error_count

    def test_sparse_size(self, tmp_path):
        f = put(tmp_path, "disco.img", b"")
        subprocess.run(["fsutil", "sparse", "setflag", str(f)], check=True, capture_output=True)
        with open(f, "r+b") as h:
            h.seek((8 << 30) - 1)       # truncate su Windows scriverebbe tutti gli zeri
            h.write(b"\0")
        full = put(tmp_path, "pieno.bin", b"x" * 100000)
        e = winfs.stat(winfs.virtual(str(f)))
        assert e.size == 8 << 30 and e.disk < MB
        assert winfs.allocated(str(full), 100000) == 100000
        listed = {k.name: k.disk for k in winfs.list_dir(winfs.virtual(str(tmp_path)))}
        assert listed["disco.img"] < MB and listed["pieno.bin"] == 100000

    def test_file_in_use(self, tmp_path):
        import ctypes
        f = put(tmp_path, "aperto.txt", b"x")
        h = ctypes.windll.kernel32.CreateFileW(str(f), 0x80000000, 0, None, 3, 0, None)
        try:
            with pytest.raises(OSError) as e:
                winfs.unlink(winfs.virtual(str(f)))
            assert "in uso" in winfs.explain(e.value)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
