"""Dischi scelti, dati salvati, lettura, pulizia e operazioni.
Tutto ciò che il server espone passa da qui."""

from __future__ import annotations

import threading
import time
from typing import Optional

from . import cleanup, programs, winfs
from .config import Config, cache_path
from .ops import OpsManager
from .rules import Rules
from .tree import Dir, Scanner, Tree, Walker
from .winfs import join, normpath


class Session:
    def __init__(self, cfg: Config, auto_scan: bool = True):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.places = winfs.places()
        self.base_rules = Rules(self.places)      # senza i programmi installati
        self.rules = self.base_rules
        self.tree: Optional[Tree] = Tree.load(cache_path())
        if self.tree and self.tree.meta.get("drives") != cfg["drives"]:
            self.tree = None
        self.from_cache = self.tree is not None
        self.scanner: Optional[Scanner] = None
        self.seq = 0                 # cresce a ogni cambiamento della vista
        self.residues: list[dict] = []
        self.ops = OpsManager(self)
        self._touched: set[str] = set()        # cartelle cambiate durante la lettura
        self._drives: tuple[float, list[winfs.Drive]] = (0.0, [])
        if self.tree:
            self._set_rules(self.tree)
            self.residues = self.tree.meta.get("residues") or []
        if auto_scan:
            self.start_scan()

    # ------------------------------------------------------------ lettura
    @property
    def scanning(self) -> bool:
        return bool(self.scanner and self.scanner.state == "running")

    def start_scan(self) -> bool:
        with self.lock:
            if self.scanning:
                return False
            ready = {d.letter for d in winfs.drives()}
            self._touched = set()
            self.scanner = Scanner([d for d in self.cfg["drives"] or [] if d in ready],
                                   self.cfg["exclude"], self._scan_finished)
            self.scanner.start()
            return True

    def cancel_scan(self) -> None:
        if self.scanner:
            self.scanner.stop.set()

    def _set_rules(self, t: Tree) -> None:
        inst = {}
        for p in t.meta.get("programs") or []:
            if p["path"] and self.base_rules.check(p["path"])["level"] != "blocked":
                inst.setdefault(p["path"], p["name"])
        self.rules = Rules(self.places, inst)

    def _scan_finished(self, tree: Tree, scanner: Scanner) -> None:
        tree.meta["errors"] = scanner.walker.error_count
        tree.meta["programs"] = programs.collect(self.places, tree)
        with self.lock:
            if scanner.stop.is_set() or scanner is not self.scanner:
                raise winfs.Cancelled()
            self.tree = tree
            self._set_rules(tree)
            self.from_cache = False
            touched, self._touched = self._touched, set()
            for p in sorted(touched):
                self.resync(p, force=p if p.count("/") > 1 else None)
        self.after_mutation()

    # ------------------------------------------------------------ modifiche
    def _touch(self, *paths: str) -> None:
        if self.scanning:
            self._touched.update(paths)

    def apply_put(self, path: str, node: Dir, big: dict) -> None:
        with self.lock:
            if self.tree:
                self.tree.put(path, node, big)
            self.seq += 1

    def apply_move(self, src: str, dst: str) -> None:
        with self.lock:
            if self.tree:
                self.tree.move(src, dst)
            self._touch(winfs.parent(src), winfs.parent(dst))
            self.seq += 1

    def resync(self, path: str, force: Optional[str] = None) -> None:
        """Riallinea una cartella al disco: file, sottocartelle sparite e nuove.
        ``force``: rilegge per intero anche questa sottocartella."""
        self._touch(path)
        if self.tree is None or path == "/":
            return
        try:
            entries = winfs.list_dir(path)
        except OSError:
            with self.lock:
                if path.count("/") > 1 and winfs.stat(path) is None:
                    self.tree.remove(path)
                self.seq += 1
            return
        with self.lock:
            new = self.tree.set_files(path, entries)
        if force and force != path and winfs.parent(force) == path and \
                any(e.is_dir and e.name == winfs.base(force) for e in entries):
            new.append(force)
        elif force == path:
            new = [path]
        for p in dict.fromkeys(new):
            w = Walker(self.cfg["exclude"])
            self.apply_put(p, w.run([p])[p], w.big)
        with self.lock:
            self.seq += 1

    def after_mutation(self) -> None:
        t = self.tree
        if t is None:
            return
        try:
            found = cleanup.find(t, self.places, self.rules)
        except Exception:  # noqa: BLE001 — informazione facoltativa
            found = []
        with self.lock:
            self.residues = found
            t.meta["residues"] = found
            self.seq += 1
            try:
                t.save(cache_path())
            except OSError:
                pass

    def refresh_path(self, path: str) -> dict:
        path = normpath(path)
        try:
            while path.count("/") > 1 and winfs.stat(path) is None:
                self.resync(path)
                path = winfs.parent(path)
            e = winfs.stat(path) if path.count("/") > 1 else None
            if e is not None and not e.is_dir:
                self.resync(winfs.parent(path))
            else:
                self.resync(path, force=path)
        except OSError as ex:
            return {"ok": False, "error": winfs.explain(ex)}
        self.after_mutation()
        return {"ok": True, "path": path}

    def close(self) -> None:
        self.cancel_scan()

    # ------------------------------------------------------------ viste
    def drive_info(self) -> list[winfs.Drive]:
        t, d = self._drives
        if time.time() - t > 10:
            d = winfs.drives()
            self._drives = (time.time(), d)
        return d

    def programs(self) -> dict:
        t = self.tree
        if t is None:
            return {"programs": [], "total": 0}
        with self.lock:
            got = programs.with_sizes(t.meta.get("programs") or [], t, self.base_rules.check)
        return {"programs": got, "total": programs.grand_total(got)}

    def big_files(self, n: int = 8) -> list[dict]:
        t = self.tree
        if t is None:
            return []
        with self.lock:
            top = sorted(t.big.items(), key=lambda kv: -kv[1][0])
        out = []
        for p, (size, mtime, _) in top:
            if self.rules.check(p)["level"] != "blocked":
                out.append({"path": p, "name": winfs.base(p), "size": size, "mtime": mtime})
                if len(out) == n:
                    break
        return out

    def status(self) -> dict:
        with self.lock:
            t = self.tree
            rec = [r for r in self.residues if r["reclaimable"]]
            return {
                "pc": winfs.pc_name(), "os": winfs.os_name(), "drives": self.cfg["drives"],
                "seq": self.seq, "scan": self.scanner.status() if self.scanner else None,
                "has_data": t is not None, "scanned_at": t.scanned_at if t else None,
                "from_cache": self.from_cache, "residues": len(rec),
                "programs_count": len(t.meta.get("programs") or []) if t else 0,
                "storages": self.storages(),
            }

    def storages(self) -> list[dict]:
        if self.tree is None:
            return []
        info = {d.letter: d for d in self.drive_info()}
        out = []
        for letter, n in self.tree.root.kids.items():
            d = info.get(letter)
            out.append({"path": "/" + letter, "label": d.label if d else f"{letter} (non collegato)",
                        "size": n.size, "files": n.nfiles,
                        "free": d.free if d else None, "total": d.total if d else None})
        return sorted(out, key=lambda s: s["path"])

    def listing(self, path: str) -> dict:
        path = normpath(path)
        t = self.tree
        if t is None:
            return {"path": path, "exists": False, "children": [], "no_data": True}
        node = t.get(path)
        res = {r["path"]: r for r in self.residues if r["reclaimable"]}
        if path == "/":
            labels = {s["path"]: s["label"] for s in self.storages()}
            entries = [winfs.Entry(n, True) for n in t.root.kids]
        else:
            labels = {}
            try:
                entries = winfs.list_dir(path)
            except OSError as e:
                if winfs.stat(path) is None and path.count("/") > 1:
                    return {"path": path, "exists": False, "children": []}
                return {"path": path, "exists": True, "children": [], "size": node.size if node else 0,
                        "files": 0, "err": winfs.explain(e)}
        kids, size, files = [], 0, 0
        inside: dict[str, int] = {}
        for rp in res:                          # quanti elementi recuperabili in ogni figlio
            if rp.startswith(path.rstrip("/") + "/"):
                first = rp[len(path.rstrip("/")) + 1:].split("/", 1)
                if len(first) == 2:
                    inside[first[0]] = inside.get(first[0], 0) + 1
        with self.lock:
            for e in entries:
                cp = join(path, e.name)
                n = node.kids.get(e.name) if node and e.is_dir else None
                r = res.get(cp)
                csize = n.size if n else e.disk
                size += csize
                files += (n.nfiles if n else 0) if e.is_dir else (0 if e.is_link else 1)
                kids.append({
                    "name": e.name, "path": cp, "is_dir": e.is_dir, "is_link": e.is_link,
                    "size": csize, "files": n.nfiles if n else None, "mtime": e.mtime or None,
                    "err": n.err if n else None, "excluded": bool(n and n.excluded),
                    "unread": e.is_dir and n is None, "cloud": e.cloud,
                    "declared": e.size if e.size - e.disk >= winfs.BIG_FILE else None,
                    "label": labels.get(cp) or self.rules.installs.get(cp.casefold()),
                    "residue": {"kind": r["kind"], "title": r["title"]} if r else None,
                    "contains_residues": inside.get(e.name, 0),
                    "protection": self.rules.check(cp)["level"],
                })
        return {"path": path, "exists": True, "size": size, "files": files,
                "err": node.err if node else None, "excluded": bool(node and node.excluded),
                "children": kids, "seq": self.seq}
