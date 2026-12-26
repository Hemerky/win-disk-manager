"""Programmi installati (registro di Windows) e giochi Steam, Epic e Xbox."""

from __future__ import annotations

import glob
import json
import os
import re
from typing import Optional

from . import winfs
from .tree import Tree
from .winfs import Places, join, normpath, virtual

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


def _int(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _read(p: str) -> str:
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _vdf(text: str, key: str) -> list[str]:
    return [v.replace("\\\\", "\\") for v in
            re.findall(r'"%s"\s+"((?:[^"\\]|\\.)*)"' % re.escape(key), text, re.IGNORECASE)]


def _registry(pl: Places) -> list[dict]:
    out, seen = [], set()
    for hive, wow in (("HKLM", False), ("HKLM", True), ("HKCU", False)):
        for sub in winfs.reg_subkeys(hive, UNINSTALL, wow):
            v = winfs.reg_values(hive, UNINSTALL + "\\" + sub, wow)
            name = str(v.get("DisplayName") or "").strip()
            if (not name or v.get("SystemComponent") == 1 or v.get("ParentKeyName")
                    or v.get("ReleaseType") or sub.startswith("Steam App ")):
                continue
            path = virtual(str(v.get("InstallLocation") or ""))
            if path is None:
                # senza cartella dichiarata: quella dell'icona, se è fra i programmi
                icon = virtual(re.sub(r",-?\d+$", "", str(v.get("DisplayIcon") or "")).strip())
                low = (icon or "").casefold()
                homes = [p.casefold() for p in pl.program_files] + [(pl.local + "/Programs").casefold()]
                if icon and any(low.startswith(h + "/") for h in homes):
                    path = winfs.parent(icon)
            key = (name.casefold(), (path or "").casefold())
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "publisher": str(v.get("Publisher") or ""),
                        "version": str(v.get("DisplayVersion") or ""), "source": "Windows",
                        "path": path, "declared": _int(v.get("EstimatedSize")) * 1024})
    return out


def _steam(pl: Places) -> list[dict]:
    root = virtual(str(winfs.reg_values("HKCU", r"Software\Valve\Steam").get("SteamPath") or ""))
    roots = [root] if root else [p + "/Steam" for p in pl.program_files]
    libs: list[str] = []
    for r in roots:
        try:
            text = _read(winfs.real(r + "/steamapps/libraryfolders.vdf"))
        except OSError:
            continue
        for lib in [r] + [virtual(x) for x in _vdf(text, "path")]:
            if lib and lib.casefold() not in [x.casefold() for x in libs]:
                libs.append(lib)
    out = []
    for lib in libs:
        apps = lib + "/steamapps"
        try:
            names = [e.name for e in winfs.list_dir(apps)]
        except OSError:
            continue
        for n in names:
            m = re.fullmatch(r"appmanifest_(\d+)\.acf", n, re.IGNORECASE)
            if not m:
                continue
            text = _read(winfs.real(join(apps, n)))
            name, folder = _vdf(text, "name"), _vdf(text, "installdir")
            if not name or not folder:
                continue
            out.append({"name": name[0], "publisher": "", "version": "", "source": "Steam",
                        "path": normpath(f"{apps}/common/{folder[0]}"),
                        "declared": _int((_vdf(text, "SizeOnDisk") or [0])[0]),
                        "extra_paths": [f"{apps}/{d}/{m.group(1)}" for d in
                                        ("workshop/content", "shadercache", "downloading")]})
    return out


def _epic(pl: Places) -> list[dict]:
    out = []
    try:
        d = winfs.real(pl.program_data + "/Epic/EpicGamesLauncher/Data/Manifests", extended=False)
    except OSError:
        return out
    for f in glob.glob(os.path.join(glob.escape(d), "*.item")):
        try:
            o = json.loads(_read(f))
            path = virtual(str(o.get("InstallLocation") or ""))
            if path and o.get("DisplayName"):
                out.append({"name": str(o["DisplayName"]), "publisher": "",
                            "version": str(o.get("AppVersionString") or ""), "source": "Epic",
                            "path": path, "declared": _int(o.get("InstallSize"))})
        except (ValueError, AttributeError):
            continue
    return out


def collect(pl: Places, tree: Tree) -> list[dict]:
    out = _steam(pl) + _epic(pl)
    for p, _ in tree.expand("/*/XboxGames/*"):
        if winfs.base(p) != "GameSave":
            out.append({"name": winfs.base(p), "publisher": "", "version": "", "source": "Xbox",
                        "path": p, "declared": 0})
    games = {g["path"].casefold() for g in out}
    out += [p for p in _registry(pl) if (p["path"] or "").casefold() not in games]
    return out


def with_sizes(programs: list[dict], tree: Tree, check) -> list[dict]:
    """Aggiunge i pesi letti dal disco. ``check``: regole senza programmi, per
    scartare cartelle dichiarate assurde (``C:\\``, ``C:\\Windows``…)."""
    out = []
    for p in programs:
        node = None
        path: Optional[str] = p["path"]
        if path and check(path)["level"] != "blocked":
            node = tree.get(path)
        extra = []
        for e in p.get("extra_paths", []):
            n = tree.get(e)
            if n is not None and n.size:
                extra.append({"path": e, "size": n.size})
        size = node.size if node else p["declared"]
        out.append({k: p[k] for k in ("name", "publisher", "version", "source")} | {
            "path": path if node else None, "size": size, "estimated": node is None,
            "drive": winfs.drive_of(path) if node and path else "",
            "extra": extra, "extra_size": sum(e["size"] for e in extra),
            "total": size + sum(e["size"] for e in extra)})
    out.sort(key=lambda g: (-g["total"], g["name"].casefold()))
    return out


def grand_total(sized: list[dict]) -> int:
    """Somma senza contare due volte i programmi che stanno nella stessa cartella."""
    paths = {g["path"].casefold() for g in sized if g["path"]}
    seen: set[str] = set()
    tot = 0
    for g in sized:
        p = (g["path"] or "").casefold()
        if p and (p in seen or any(p.startswith(o + "/") for o in paths)):
            continue
        seen.add(p)
        tot += g["total"]
    return tot
