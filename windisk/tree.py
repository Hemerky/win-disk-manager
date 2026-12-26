"""Albero delle CARTELLE con le dimensioni, e lettura parallela del disco.

I singoli file non sono nell'albero (su un PC sono spesso più di un milione):
quando si apre una cartella i suoi file vengono letti dal disco in quel
momento. Dalla lettura si conservano solo i file grandi, per la Panoramica e
la ricerca dei doppioni.
"""

from __future__ import annotations

import fnmatch
import json
import os
import threading
import time
from typing import Iterable, Optional

from . import winfs
from .winfs import join, normpath

CACHE_VERSION = 1
BIG_FILE = 50 * 1024 * 1024


class Dir:
    __slots__ = ("name", "mtime", "own_size", "own_files", "own_newest", "kids",
                 "err", "excluded", "size", "nfiles", "ndirs", "newest")

    def __init__(self, name: str, mtime: int = 0):
        self.name = name
        self.mtime = mtime
        self.own_size = 0         # solo i file direttamente nella cartella
        self.own_files = 0
        self.own_newest = 0
        self.kids: dict[str, Dir] = {}
        self.err: Optional[str] = None
        self.excluded = False
        self.size = self.nfiles = self.ndirs = self.newest = 0    # totali

    def total_up(self) -> None:
        kids = self.kids.values()
        self.size = self.own_size + sum(k.size for k in kids)
        self.nfiles = self.own_files + sum(k.nfiles for k in kids)
        self.ndirs = len(self.kids) + sum(k.ndirs for k in kids)
        self.newest = max([self.own_newest] + [k.newest for k in kids])


def recompute(node: Dir) -> None:
    order, stack = [], [node]
    while stack:
        n = stack.pop()
        order.append(n)
        stack.extend(n.kids.values())
    for n in reversed(order):
        n.total_up()


class Excluder:
    def __init__(self, patterns: Iterable[str]):
        self.plain: list[str] = []
        self.globs: list[str] = []
        for p in patterns:
            if not str(p).strip():
                continue
            n = normpath(str(p).strip()).casefold()
            (self.globs if any(c in n for c in "*?") else self.plain).append(n)

    def __call__(self, path: str) -> bool:
        if not self.plain and not self.globs:
            return False
        p = path.casefold()
        return p in self.plain or any(fnmatch.fnmatchcase(p, g) for g in self.globs)


class Walker:
    """Legge una o più cartelle con tutto il contenuto, senza seguire
    collegamenti e junction."""

    def __init__(self, exclude: Iterable[str] = (), workers: int = 6,
                 stop: Optional[threading.Event] = None):
        self.excluded = Excluder(exclude)
        self.workers = max(1, min(int(workers), 32))
        self.stop = stop or threading.Event()
        self.files = self.dirs = self.bytes = 0
        self.links = self.cloud = 0
        self.current = ""
        self.errors: list[dict] = []
        self.error_count = 0
        self.big: dict[str, tuple[int, int]] = {}
        self._cv = threading.Condition()
        self._todo: list[tuple[Dir, str]] = []
        self._busy = 0

    def run(self, paths: list[str]) -> dict[str, Dir]:
        out = {}
        for p in paths:
            out[p] = Dir(winfs.base(p))
            self._todo.append((out[p], p))
        threads = [threading.Thread(target=self._work, daemon=True) for _ in range(self.workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if self.stop.is_set():
            raise winfs.Cancelled()
        for n in out.values():
            recompute(n)
        return out

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._todo and self._busy and not self.stop.is_set():
                    self._cv.wait(0.2)
                if self.stop.is_set() or not self._todo:
                    self._cv.notify_all()
                    return
                node, path = self._todo.pop()
                self._busy += 1
            new: list[tuple[Dir, str]] = []
            try:
                new = self._read(node, path)
            except Exception as e:  # noqa: BLE001 — una cartella strana non ferma la lettura
                node.err = str(e)
            finally:
                with self._cv:
                    self._busy -= 1
                    self._todo.extend(new)
                    self._cv.notify_all()

    def _read(self, node: Dir, path: str) -> list[tuple[Dir, str]]:
        self.current = path
        try:
            entries = winfs.list_dir(path)
        except OSError as e:
            node.err = winfs.explain(e)
            with self._cv:
                self.error_count += 1
                if len(self.errors) < 500:
                    self.errors.append({"path": path, "error": node.err})
            return []
        new, links, cloud, big = [], 0, 0, {}
        for e in entries:
            if e.is_link:
                links += 1
            elif e.is_dir:
                child = Dir(e.name, e.mtime)
                node.kids[e.name] = child
                cp = join(path, e.name)
                if self.excluded(cp):
                    child.excluded = True
                else:
                    new.append((child, cp))
            else:
                node.own_files += 1
                node.own_size += e.size
                node.own_newest = max(node.own_newest, e.mtime)
                cloud += e.cloud
                if e.size >= BIG_FILE:
                    big[join(path, e.name)] = (e.size, e.mtime)
        with self._cv:
            self.dirs += 1
            self.files += node.own_files
            self.bytes += node.own_size
            self.links += links
            self.cloud += cloud
            self.big.update(big)
        return new


class Tree:
    def __init__(self) -> None:
        self.root = Dir("/")
        self.big: dict[str, tuple[int, int]] = {}
        self.scanned_at: Optional[float] = None
        self.meta: dict = {}

    # ------------------------------------------------------------ accesso
    def chain(self, path: str) -> list[Dir]:
        """Nodi dalla radice a ``path`` compreso; vuoto se non c'è."""
        node, out = self.root, [self.root]
        for part in [p for p in normpath(path).split("/") if p]:
            nxt = node.kids.get(part)
            if nxt is None:           # Windows non distingue le maiuscole
                low = part.casefold()
                nxt = next((k for n, k in node.kids.items() if n.casefold() == low), None)
            if nxt is None:
                return []
            node = nxt
            out.append(node)
        return out

    def get(self, path: str) -> Optional[Dir]:
        c = self.chain(path)
        return c[-1] if c else None

    def expand(self, pattern: str) -> list[tuple[str, Dir]]:
        """Cartelle che corrispondono a un percorso con ``*`` (un livello)."""
        cur = [("/", self.root)]
        for part in [p for p in pattern.split("/") if p]:
            low = part.casefold()
            cur = [(join(p, n), k) for p, d in cur for n, k in d.kids.items()
                   if fnmatch.fnmatchcase(n.casefold(), low)]
        return cur

    # ------------------------------------------------------------ modifiche
    def _up(self, path: str) -> None:
        for n in reversed(self.chain(path)):
            n.total_up()

    def _drop_big(self, path: str) -> dict[str, tuple[int, int]]:
        gone = {p: v for p, v in self.big.items() if p == path or p.startswith(path + "/")}
        for p in gone:
            del self.big[p]
        return gone

    def remove(self, path: str) -> None:
        self._drop_big(path)
        par = self.get(winfs.parent(path))
        if par is not None and par.kids.pop(winfs.base(path), None) is not None:
            self._up(winfs.parent(path))

    def put(self, path: str, node: Dir, big: dict) -> None:
        par = self.get(winfs.parent(path))
        if par is None:
            return
        self._drop_big(path)
        node.name = winfs.base(path)
        par.kids[node.name] = node
        self.big.update(big)
        self._up(winfs.parent(path))

    def move(self, src: str, dst: str) -> None:
        node = self.get(src)
        big = {dst + p[len(src):]: v for p, v in self._drop_big(src).items()}
        self.remove(src)
        if node is not None:
            self.put(dst, node, big)
        else:
            self.big.update(big)

    def set_files(self, path: str, entries: list[winfs.Entry]) -> list[str]:
        """Aggiorna i file di una cartella e toglie le sottocartelle sparite.
        Restituisce le sottocartelle nuove, ancora da leggere."""
        node = self.get(path)
        if node is None:
            return []
        files = [e for e in entries if not e.is_dir and not e.is_link]
        node.own_size = sum(e.size for e in files)
        node.own_files = len(files)
        node.own_newest = max([e.mtime for e in files], default=0)
        node.err = None
        for p in [p for p in self.big if winfs.parent(p) == path]:
            del self.big[p]
        self.big.update({join(path, e.name): (e.size, e.mtime) for e in files if e.size >= BIG_FILE})
        names = {e.name for e in entries if e.is_dir}
        for n in [n for n in node.kids if n not in names]:
            self._drop_big(join(path, n))
            del node.kids[n]
        self._up(path)
        return [join(path, n) for n in names if n not in node.kids]

    # ------------------------------------------------------------ cache
    def save(self, path: str) -> None:
        # righe piatte [indice del padre, nome, …]: nessun limite di profondità
        rows: list[list] = []
        stack = [(self.root, -1)]
        while stack:
            n, pi = stack.pop()
            row = [pi, n.name, n.mtime, n.own_size, n.own_files, n.own_newest]
            if n.err or n.excluded:
                row += [n.err, int(n.excluded)]
            rows.append(row)
            i = len(rows) - 1
            stack.extend((k, i) for k in n.kids.values())
        data = json.dumps({"version": CACHE_VERSION, "scanned_at": self.scanned_at,
                           "meta": self.meta, "big": self.big, "dirs": rows},
                          separators=(",", ":"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write(data)
        os.replace(tmp, path)

    @staticmethod
    def load(path: str) -> Optional["Tree"]:
        try:
            with open(path, encoding="ascii") as f:
                o = json.load(f)
            if o.get("version") != CACHE_VERSION:
                return None
            t = Tree()
            nodes: list[Dir] = []
            for r in o["dirs"]:
                n = Dir(r[1], r[2])
                n.own_size, n.own_files, n.own_newest = r[3], r[4], r[5]
                if len(r) > 6:
                    n.err, n.excluded = r[6], bool(r[7])
                if r[0] >= 0:
                    nodes[r[0]].kids[n.name] = n
                nodes.append(n)
            t.root = nodes[0]
            t.big = {p: (v[0], v[1]) for p, v in o["big"].items()}
            t.scanned_at, t.meta = o["scanned_at"], o["meta"]
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            return None
        recompute(t.root)
        return t


class Scanner:
    """Lettura completa dei dischi scelti, in un thread separato."""

    def __init__(self, drives: list[str], exclude: list[str], workers: int, on_finish):
        self.drives = drives
        self.stop = threading.Event()
        self.walker = Walker(exclude, workers, self.stop)
        self.on_finish = on_finish
        self.state = "running"        # running | done | failed | cancelled
        self.phase = ""
        self.fatal: Optional[str] = None
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: Optional[float] = None) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        try:
            if not self.drives:
                raise OSError("Nessuno dei dischi scelti è collegato.")
            t = Tree()
            for p, n in self.walker.run(["/" + d for d in self.drives]).items():
                if n.err:
                    raise OSError(f"{winfs.show(p)}: {n.err}")
                t.root.kids[n.name] = n
            recompute(t.root)
            t.big = self.walker.big
            t.scanned_at = time.time()
            t.meta = {"drives": self.drives,
                      "duration": round(t.scanned_at - self.started_at, 1)}
            self.phase = "programmi e pulizia"
            self.on_finish(t, self)
            self.state = "done"
        except winfs.Cancelled:
            self.state = "cancelled"
        except Exception as e:  # noqa: BLE001 — la lettura non deve far cadere l'app
            self.fatal = str(e)
            self.state = "failed"

    def status(self) -> dict:
        w = self.walker
        return {"state": self.state, "phase": self.phase, "files": w.files, "dirs": w.dirs,
                "bytes": w.bytes, "errors": w.error_count, "current": winfs.show(w.current or "/"),
                "fatal": self.fatal}
