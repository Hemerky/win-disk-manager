"""Spazio recuperabile: temporanei, cache, vecchi installer e doppioni.

Solo SEGNALAZIONE: questo modulo non cancella mai nulla.
"""

from __future__ import annotations

import hashlib
import os
import time

from . import winfs
from .rules import Rules
from .tree import Tree
from .winfs import Entry, Places, join

MIN_SIZE = 1024 * 1024
TEMP_AGE = 24 * 3600              # i temporanei di oggi possono servire a chi li sta usando
INSTALLER_AGE = 30 * 24 * 3600
INSTALLER_EXT = (".exe", ".msi", ".msix", ".msixbundle", ".appx", ".iso", ".img")
PARTIAL_EXT = (".crdownload", ".part", ".partial", ".download")

_hashes: dict[tuple, str] = {}


def _cache_patterns(pl: Places) -> list[tuple[str, str]]:
    lo, ro = pl.local, pl.roaming
    out = []
    for name, d in (("Google Chrome", "Google/Chrome"), ("Microsoft Edge", "Microsoft/Edge"),
                    ("Brave", "BraveSoftware/Brave-Browser"), ("Vivaldi", "Vivaldi")):
        for c in ("Cache", "Code Cache", "GPUCache"):
            out.append((f"Cache di {name}", f"{lo}/{d}/User Data/*/{c}"))
    out += [
        ("Cache di Firefox", f"{lo}/Mozilla/Firefox/Profiles/*/cache2"),
        ("Cache Internet di Windows", f"{lo}/Microsoft/Windows/INetCache"),
        ("Cache degli shader DirectX", f"{lo}/D3DSCache"),
        ("Cache degli shader NVIDIA", f"{lo}/NVIDIA/DXCache"),
        ("Cache degli shader NVIDIA", f"{lo}/NVIDIA/GLCache"),
        ("Cache degli shader AMD", f"{lo}/AMD/DxCache"),
        ("Dump dei programmi andati in crash", f"{lo}/CrashDumps"),
        ("Cache di pip (Python)", f"{lo}/pip/Cache"),
        ("Cache di npm (Node.js)", f"{lo}/npm-cache"),
        ("Cache di Yarn", f"{lo}/Yarn/Cache"),
    ]
    for name, d in (("Discord", "discord"), ("Visual Studio Code", "Code"), ("Slack", "Slack")):
        out += [(f"Cache di {name}", f"{ro}/{d}/{c}") for c in ("Cache", "Code Cache", "CachedData")]
    return out


def is_old(newest: int, now: float) -> bool:
    return newest < now - TEMP_AGE


def _item(path: str, size: int, kind: str, title: str, detail: str, **kw) -> dict:
    return {"path": path, "name": winfs.base(path), "size": size, "kind": kind, "title": title,
            "detail": detail, "is_dir": True, "contents": False, "reclaimable": True,
            "same_as": None, "open": None, **kw}


def find(tree: Tree, pl: Places, rules: Rules) -> list[dict]:
    now = time.time()
    out: list[dict] = []

    # ---- temporanei
    for path, title in ((pl.temp, "File temporanei"), (pl.windows + "/Temp", "File temporanei di Windows")):
        node = tree.get(path)
        if node is None or node.err:
            continue
        try:
            entries = winfs.list_dir(path)
        except OSError:
            continue
        size = sum(e.disk for e in entries if not e.is_dir and is_old(e.mtime, now))
        size += sum(k.size for k in node.kids.values() if is_old(max(k.newest, k.mtime), now))
        if size >= MIN_SIZE:
            out.append(_item(path, size, "temp", title,
                             "Lasciati qui dai programmi e di solito non più utili. Quelli di meno "
                             "di 24 ore e quelli in uso non vengono toccati.", contents=True))

    # ---- cache
    for title, pat in _cache_patterns(pl):
        for path, node in tree.expand(pat):
            if node.size >= MIN_SIZE:
                out.append(_item(path, node.size, "cache", title,
                                 "Il programma la ricrea da solo quando serve; all'inizio potrebbe "
                                 "essere un po' più lento. Chiudilo prima di svuotarla.", contents=True))

    # ---- installer e download interrotti
    if tree.get(pl.downloads) is not None:
        try:
            files = [e for e in winfs.list_dir(pl.downloads) if not e.is_dir and not e.is_link]
        except OSError:
            files = []
        for e in files:
            low = e.name.lower()
            if e.disk < MIN_SIZE:
                continue
            if low.endswith(PARTIAL_EXT) and is_old(e.mtime, now):
                out.append(_item(join(pl.downloads, e.name), e.disk, "partial", "Download interrotto",
                                 "Download non completato, fermo da più di un giorno.", is_dir=False))
            elif low.endswith(INSTALLER_EXT) and e.mtime < now - INSTALLER_AGE:
                out.append(_item(join(pl.downloads, e.name), e.disk, "installer", "Vecchio installer",
                                 "È in Download da più di 30 giorni. Se il programma è già installato "
                                 "non serve più.", is_dir=False))

    listed = {r["path"] for r in out}
    out += [d for d in duplicates(tree, rules) if d["path"] not in listed]

    # ---- spazio di Windows: si libera da Windows, non da qui
    for d in tree.root.kids:
        for name, title, detail, target in (
            ("Windows.old", "Versione precedente di Windows",
             "Serve per tornare indietro dopo un aggiornamento. Si elimina da Impostazioni → Sistema "
             "→ Archiviazione → File temporanei.", "storage"),
            ("$Recycle.Bin", "Cestino", "Lo spazio si libera quando svuoti il Cestino.", "recyclebin"),
        ):
            n = tree.get(f"/{d}/{name}")
            if n is not None and n.size >= MIN_SIZE:
                out.append(_item(f"/{d}/{name}", n.size, "windows", title, detail,
                                 reclaimable=False, open=target))
        for name, title, detail in (
            ("hiberfil.sys", "File di ibernazione",
             "Lo usano ibernazione e avvio rapido. È Windows a gestirlo."),
            ("pagefile.sys", "Memoria virtuale", "Serve a Windows quando la RAM non basta."),
        ):
            p = f"/{d}/{name}"
            size = tree.big.get(p, (0, 0))[0]
            if size:
                out.append(_item(p, size, "windows", title, detail, reclaimable=False, is_dir=False))
    out.sort(key=lambda r: (not r["reclaimable"], -r["size"]))
    return out


# ------------------------------------------------------------ doppioni

def _sample(path: str, size: int, mtime: int) -> str:
    """Impronta di tre pezzi del file (inizio, metà, fine)."""
    key = (path, size, mtime)
    if key not in _hashes:
        h = hashlib.blake2b(digest_size=16)
        with open(winfs.real(path), "rb") as f:
            for off in (0, size // 2, max(0, size - (1 << 20))):
                f.seek(off)
                h.update(f.read(1 << 20))
        _hashes[key] = h.hexdigest()
    return _hashes[key]


def duplicates(tree: Tree, rules: Rules) -> list[dict]:
    by_size: dict[int, list[str]] = {}
    for p, (_, _, size) in tree.big.items():
        if rules.check(p)["level"] == "ok":       # mai fra programmi e file di sistema
            by_size.setdefault(size, []).append(p)
    out = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        groups: dict[str, list[tuple[Entry, str]]] = {}
        ids = set()
        for p in paths:
            try:
                e = winfs.stat(p)
                if e is None or e.is_link or e.cloud or e.size != size:
                    continue
                s = os.stat(winfs.real(p))
                if (s.st_dev, s.st_ino) in ids:
                    continue                       # hard link: è lo stesso file
                ids.add((s.st_dev, s.st_ino))
                groups.setdefault(_sample(p, size, e.mtime), []).append((e, p))
            except OSError:
                continue
        for g in groups.values():
            g.sort(key=lambda x: (x[0].mtime, len(x[1]), x[1]))    # si tiene il più vecchio
            for e, p in g[1:]:
                out.append(_item(p, e.disk, "duplicate", "Possibile doppione",
                                 "Stessa dimensione e stesso contenuto all'inizio, a metà e alla fine "
                                 "(il file non è stato confrontato per intero). Prima di eliminarlo "
                                 "controlla che una delle due copie non sia un tuo backup.",
                                 is_dir=False, same_as=g[0][1]))
    return out
