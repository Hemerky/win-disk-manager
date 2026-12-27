"""Operazioni sui file: elimina / sposta / rinomina.

REGOLA D'ORO: i dati salvati servono solo a visualizzare. Ogni azione
1. (prepare) rilegge dal disco gli elementi scelti, ne ricalcola il peso e
   applica le protezioni;
2. (execute) appena prima di agire ricontrolla che ogni elemento sia ancora
   quello confermato; se no, non lo tocca.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from typing import Optional

from . import winfs
from .cleanup import is_old
from .config import actions_log_path
from .rules import valid_name
from .tree import Walker
from .winfs import Cancelled, base, explain, join, normpath, parent, show


def log_action(entry: dict) -> None:
    try:
        p = actions_log_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8", errors="replace") as f:
            f.write(json.dumps(dict(entry, ts=time.strftime("%Y-%m-%d %H:%M:%S")),
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.state = "running"   # running | done | failed | cancelled
        self.total = 0
        self.done = 0
        self.unit = "elementi"
        self.current = ""
        self.note = ""
        self.results: list[dict] = []
        self.started = time.time()
        self.finished: Optional[float] = None
        self.error: Optional[str] = None
        self.cancel = threading.Event()

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "state": self.state, "total": self.total,
                "done": self.done, "unit": self.unit, "current": self.current, "note": self.note,
                "results": self.results, "error": self.error,
                "elapsed": round((self.finished or time.time()) - self.started, 1)}


def _sig(e: winfs.Entry) -> list:
    return [e.is_dir, e.is_link] + ([] if e.is_dir else [e.size, e.mtime])


class OpsManager:
    PLAN_TTL = 900

    def __init__(self, session):
        self.s = session
        self.plans: dict[str, dict] = {}
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._busy = threading.Lock()   # una sola operazione alla volta

    @property
    def busy(self) -> bool:
        return self._busy.locked()

    def job(self, job_id: str) -> Optional[Job]:
        return self.jobs.get(job_id)

    # ------------------------------------------------------------ prepare
    def prepare(self, action: str, paths: list[str], dest: str = "", new_name: str = "",
                contents: bool = False) -> dict:
        if action not in ("delete", "move", "rename"):
            raise ValueError("Azione sconosciuta")
        clean = set()
        for p in paths:
            v = None
            try:
                v = winfs.canonical(normpath(str(p)))
            except OSError:
                pass
            if v is None:
                raise ValueError(f"Percorso non valido: {p}")
            clean.add(v)
        paths = sorted(p for p in clean if not any(p.startswith(q + "/") for q in clean))
        if not paths:
            raise ValueError("Nessun elemento selezionato")
        if contents:
            # "Svuota" vale solo per le cartelle proposte in Pulizia
            allowed = {r["path"] for r in self.s.residues if r["contents"]}
            if action != "delete" or any(p not in allowed for p in paths):
                raise ValueError("Questa cartella non può essere svuotata da qui.")
        if action == "rename":
            if len(paths) != 1:
                raise ValueError("Si può rinominare un elemento alla volta")
            err = valid_name(new_name)
            if err:
                raise ValueError(err)
            if new_name == base(paths[0]):
                raise ValueError("Il nome è uguale a quello attuale.")

        rules = self.s.rules
        problems: list[str] = []
        warnings: list[str] = []
        blocked = typed = changed_any = False
        cross = False
        dest_names: set[str] = set()

        if action == "move":
            if not dest.strip():
                raise ValueError("Scegli la cartella di destinazione")
            dest, why = self._check_dest(normpath(dest.strip()))
            if why:
                problems.append(why)
                blocked = True
            else:
                pr = rules.check(join(dest, "x"))
                if pr["level"] == "blocked":
                    problems.append(f"Destinazione non consentita: {pr['reason']}")
                    blocked = True
                elif pr["level"] == "warn":
                    typed = True
                    warnings.append(f"Destinazione delicata: {pr['reason']}")
                dest_names = {e.name.casefold() for e in winfs.list_dir(dest)}
                cross = any(winfs.drive_of(p) != winfs.drive_of(dest) for p in paths)

        items: list[dict] = []
        for p in paths:
            pr = {"level": "ok", "reason": ""} if contents else rules.check(p)
            it: dict = {"path": p, "name": base(p), "protection": pr, "contents": contents,
                        "changed": False}
            items.append(it)
            blocked |= pr["level"] == "blocked"
            typed |= pr["level"] == "warn"
            try:
                live = winfs.stat(p)
            except OSError as e:
                raise ValueError(f"{show(p)}: {explain(e)}") from e
            it["exists"] = live is not None
            if live is None:
                it["changed"] = changed_any = True
                self.s.resync(parent(p))
                continue
            it.update(is_dir=live.is_dir, is_link=live.is_link, size=live.disk, copy_size=live.size,
                      files=1, dirs=0,
                      sig=_sig(live))
            node = self.s.tree.get(p) if self.s.tree and live.is_dir else None
            if live.is_dir:
                it.update(size=node.size if node else 0, files=node.nfiles if node else None)
                if pr["level"] != "blocked" and (action == "delete" or cross):
                    w = Walker()
                    sub = w.run([p])[p]
                    it.update(size=sub.size, copy_size=w.declared, files=sub.nfiles,
                              dirs=sub.ndirs, links=w.links)
                    if sub.err:
                        problems.append(f"{show(p)}: {sub.err}")
                        blocked = True
                    elif w.error_count:
                        msg = f"{show(p)}: {w.error_count} sottocartelle non leggibili"
                        if action == "move":
                            problems.append(msg + ": non posso copiarla per intero.")
                            blocked = True
                        else:
                            warnings.append(msg + ": l'eliminazione potrebbe essere incompleta.")
                    if cross and w.links:
                        problems.append(f"{show(p)} contiene {w.links} collegamenti, che non si possono "
                                        "copiare su un altro disco.")
                        blocked = True
                    if cross and w.cloud:
                        problems.append(f"{show(p)} contiene file presenti solo su OneDrive: "
                                        "scaricali prima di spostarla.")
                        blocked = True
                    it["changed"] = node is None or (node.size, node.nfiles) != (sub.size, sub.nfiles)
                    if it["changed"]:
                        self.s.apply_put(p, sub, w.big)
                    if contents:
                        self._measure_contents(it)
            elif cross and (live.is_link or live.cloud):
                problems.append(f"{show(p)}: un collegamento o un file presente solo su OneDrive non "
                                "si può copiare su un altro disco.")
                blocked = True
            changed_any |= it["changed"]
            if action == "move" and not problems:
                if dest.casefold() == parent(p).casefold():
                    problems.append(f"{it['name']} è già in {show(dest)}.")
                elif (dest + "/").casefold().startswith(p.casefold() + "/"):
                    problems.append(f"Non si può spostare {show(p)} dentro se stessa.")
                elif it["name"].casefold() in dest_names:
                    problems.append(f"In {show(dest)} esiste già un elemento chiamato {it['name']}.")
                blocked |= bool(problems)

        existing = [i for i in items if i["exists"]]
        total = sum(i.get("size") or 0 for i in existing)
        if not existing:
            blocked = True
            problems.append("Nessuno degli elementi esiste più: vista aggiornata.")
        if action == "rename" and existing:
            target = join(parent(paths[0]), new_name)
            # cambiare solo maiuscole/minuscole è permesso
            if new_name.casefold() != base(paths[0]).casefold() and winfs.stat(target):
                problems.append(f"Esiste già un elemento chiamato {new_name}.")
                blocked = True
            pr = rules.check(target)
            if pr["level"] == "blocked":
                problems.append(f"Nome non consentito qui: {pr['reason']}")
                blocked = True
        if cross and not blocked:
            free = shutil.disk_usage(winfs.real(dest)).free
            # la copia di un file sparse occupa tutta la dimensione dichiarata
            if sum(i["copy_size"] for i in existing) > free:
                problems.append(f"Su {winfs.drive_of(dest)} non c'è abbastanza spazio.")
                blocked = True
            else:
                warnings.append("Sposti su un altro disco: i dati vengono copiati, controllati e solo "
                                "dopo eliminati dall'origine. Può volerci tempo.")
        plan = {
            "id": uuid.uuid4().hex, "action": action, "items": items, "dest": dest,
            "new_name": new_name, "contents": contents, "changed": changed_any, "blocked": blocked,
            "problems": problems, "warnings": warnings, "needs_typed_confirm": typed,
            "confirm_word": "ELIMINA" if action == "delete" else "CONFERMO",
            "total_size": total, "total_files": sum(i.get("files") or 0 for i in existing),
            "can_recycle": action == "delete" and not contents and
            all(winfs.can_recycle(i["path"]) for i in existing),
            "recycle_default": bool(self.s.cfg["recycle"]),
            "created": time.time(),
        }
        with self._lock:
            now = time.time()
            self.plans = {k: v for k, v in self.plans.items() if now - v["created"] < self.PLAN_TTL}
            self.plans[plan["id"]] = plan
        return plan

    @staticmethod
    def _check_dest(dest: str) -> tuple[str, str]:
        missing = f"La cartella di destinazione {show(dest)} non esiste."
        try:
            v = winfs.virtual(os.path.realpath(winfs.real(dest, extended=False)))
            if v is None:
                return dest, "La destinazione deve stare su un disco del PC."
            e = winfs.stat(v)
            # la radice di un disco non ha un nome: basta che si legga
            if v.count("/") == 1:
                winfs.list_dir(v)
            elif e is None or not e.is_dir:
                return dest, missing
            return v, ""
        except OSError:
            return dest, missing

    @staticmethod
    def _eligible(path: str) -> list[winfs.Entry]:
        """Contenuto da eliminare quando si svuota una cartella: per i
        temporanei, solo ciò che non viene toccato da almeno un giorno."""
        out, now = [], time.time()
        for e in winfs.list_dir(path):
            newest = e.mtime
            if e.is_dir:
                w = Walker()
                newest = max(newest, w.run([join(path, e.name)])[join(path, e.name)].newest)
            if is_old(newest, now):
                out.append(e)
        return out

    def _measure_contents(self, it: dict) -> None:
        kind = next((r["kind"] for r in self.s.residues if r["path"] == it["path"]), "")
        it["old_only"] = kind == "temp"
        if not it["old_only"]:
            return
        size = files = dirs = 0
        for e in self._eligible(it["path"]):
            if e.is_dir:
                n = Walker().run([join(it["path"], e.name)])[join(it["path"], e.name)]
                size, files, dirs = size + n.size, files + n.nfiles, dirs + n.ndirs + 1
            else:
                size, files = size + e.disk, files + 1
        it.update(size=size, files=files, dirs=dirs, changed=False)

    # ------------------------------------------------------------ execute
    def execute(self, plan_id: str, typed: str = "", permanent: bool = False) -> Job:
        with self._lock:
            plan = self.plans.get(plan_id)
        if plan is None or time.time() - plan["created"] > self.PLAN_TTL:
            raise ValueError("Conferma scaduta o già usata: ripeti l'operazione.")
        if plan["blocked"]:
            raise ValueError("Operazione bloccata: " + "; ".join(plan["problems"]))
        if plan["needs_typed_confirm"] and typed.strip().upper() != plan["confirm_word"]:
            raise ValueError(f"Per confermare devi digitare {plan['confirm_word']}.")
        if not self._busy.acquire(blocking=False):
            raise ValueError("C'è già un'operazione in corso: attendi che finisca.")
        with self._lock:
            self.plans.pop(plan_id, None)
        job = Job(plan["action"])
        self.jobs[job.id] = job
        recycle = plan["can_recycle"] and not permanent
        threading.Thread(target=self._run_job, args=(job, plan, recycle), daemon=True).start()
        return job

    def _run_job(self, job: Job, plan: dict, recycle: bool) -> None:
        items = [i for i in plan["items"] if i["exists"]]
        try:
            if plan["action"] == "delete" and not recycle:
                job.total = sum((i["files"] or 0) + i["dirs"] + (1 if i["is_dir"] else 0) for i in items)
            else:
                job.total = len(items)
            for it in items:
                if job.cancel.is_set():
                    break
                res: dict = {"path": it["path"], "ok": False}
                job.current = show(it["path"])
                try:
                    self._do_item(job, plan, it, recycle, res)
                except Cancelled:
                    res.setdefault("error", "Interrotto.")
                except OSError as e:
                    res["error"] = explain(e)
                job.results.append(res)
                log_action({"action": plan["action"], "recycle": recycle, "contents": it["contents"],
                            **{k: v for k, v in res.items() if k != "details"}})
            job.state = "cancelled" if job.cancel.is_set() else "done"
        except Exception as e:  # noqa: BLE001
            job.error = f"Errore inatteso: {e!r}"
            job.state = "failed"
        finally:
            try:
                self.s.after_mutation()
            finally:
                job.finished = time.time()
                job.current = ""
                self._busy.release()

    def _do_item(self, job: Job, plan: dict, it: dict, recycle: bool, res: dict) -> None:
        path = it["path"]
        live = winfs.stat(path)
        if live is None or _sig(live) != it["sig"]:
            why = "non esiste più" if live is None else "è cambiato dopo la conferma"
            res["error"] = f"Non eseguito: l'elemento {why}. Vista aggiornata."
            self.s.resync(parent(path))
            return
        if plan["action"] == "delete":
            if it["contents"]:
                return self._empty(job, it, res)
            if recycle:
                try:
                    winfs.recycle(path)
                    res.update(ok=True, note="nel Cestino")
                finally:
                    self.s.resync(parent(path), force=path if winfs.stat(path) else None)
                job.done += 1
                return
            errors: list[str] = []
            self._delete(job, path, live.is_dir, errors)
            if job.cancel.is_set():
                res["error"] = "Interrotto: eliminazione parziale."
            elif errors:
                res.update(error=f"{len(errors)} elementi non eliminati", details=errors[:50])
            else:
                res["ok"] = True
            self.s.resync(parent(path), force=None if res["ok"] else path)
            return

        dst = join(parent(path), plan["new_name"]) if plan["action"] == "rename" \
            else join(plan["dest"], it["name"])
        try:
            winfs.rename(path, dst)
        except OSError as e:
            if plan["action"] != "move" or not winfs.is_cross_device(e):
                raise
            if "links" not in it and it["is_dir"]:
                # altro disco montato dentro una cartella: prepare non l'ha controllato
                raise OSError("la destinazione è su un altro disco montato in una cartella: "
                              "non supportato") from e
            return self._move_across(job, it, path, dst, res)
        self.s.apply_move(path, dst)
        self.s.resync(parent(path))
        self.s.resync(parent(dst))
        job.done += 1
        res.update(ok=True, dest=dst)

    # ------------------------------------------------------------ eliminazione
    def _delete(self, job: Job, path: str, is_dir: bool, errors: list[str]) -> None:
        """Eliminazione definitiva. Collegamenti e junction vengono tolti senza
        mai entrare in ciò a cui puntano."""
        def attempt(fn, p: str) -> None:
            job.current = show(p)
            try:
                fn(p)
            except FileNotFoundError:
                pass
            except OSError as e:
                if fn is winfs.rmdir and errors:
                    return              # non vuota perché dentro è rimasto qualcosa
                errors.append(f"{show(p)}: {explain(e)}")
            finally:
                job.done += 1

        if not is_dir:
            return attempt(winfs.unlink, path)
        stack: list[tuple[str, bool]] = [(path, False)]
        while stack and not job.cancel.is_set():
            p, visited = stack.pop()
            if visited:
                attempt(winfs.rmdir, p)
                continue
            stack.append((p, True))
            try:
                entries = winfs.list_dir(p)
            except OSError as e:
                errors.append(f"{show(p)}: {explain(e)}")
                stack.pop()
                continue
            for e in entries:
                if job.cancel.is_set():
                    return
                if e.is_dir:
                    stack.append((join(p, e.name), False))
                else:
                    attempt(winfs.unlink, join(p, e.name))

    def _empty(self, job: Job, it: dict, res: dict) -> None:
        path = it["path"]
        errors: list[str] = []
        entries = self._eligible(path) if it["old_only"] else winfs.list_dir(path)
        for e in entries:
            if job.cancel.is_set():
                break
            self._delete(job, join(path, e.name), e.is_dir, errors)
        self.s.resync(path, force=path)
        if job.cancel.is_set():
            res["error"] = "Interrotto: svuotata solo in parte."
        else:
            res["ok"] = True            # i file in uso sono normali: si riprova più tardi
            if errors:
                res.update(note=f"{len(errors)} elementi in uso o protetti sono rimasti",
                           details=errors[:50])

    # ------------------------------------------------------------ altro disco
    def _move_across(self, job: Job, it: dict, src: str, dst: str, res: dict) -> None:
        """Copia con un nome provvisorio, controlla, dà il nome definitivo e solo
        allora elimina l'originale."""
        job.note = ("Copio i dati sull'altro disco, controllo la copia e solo dopo elimino "
                    "l'originale. Se interrompi, l'originale resta intatto.")
        job.unit = "byte"
        job.total, job.done = max(it["copy_size"], 1), 0
        tmp = f"{dst}.{uuid.uuid4().hex[:8]}.parziale"
        copied: list[tuple[str, list]] = []
        try:
            self._copy(job, src, tmp, it["is_dir"], copied, res)
            for p, sig in copied:
                a, b = winfs.stat(p), winfs.stat(tmp + p[len(src):])
                if a is None or _sig(a) != sig:
                    raise OSError(f"{show(p)} è cambiato durante la copia")
                if b is None or b.is_dir != a.is_dir or b.size != a.size:
                    raise OSError(f"copia di {show(p)} diversa dall'originale")
            winfs.rename(tmp, dst)
        except (OSError, Cancelled) as e:
            trash: list[str] = []
            scratch = Job("cleanup")
            t = winfs.stat(tmp)
            if t is not None:
                self._delete(scratch, tmp, t.is_dir, trash)
            left = f" È rimasta la copia parziale {show(tmp)}." if trash else ""
            why = "Interrotto" if isinstance(e, Cancelled) else f"Copia non riuscita ({explain(e)})"
            res["error"] = f"{why}: l'originale è intatto.{left}"
            self.s.resync(parent(dst))
            return
        # Si eliminano solo gli elementi copiati: ciò che è arrivato nel
        # frattempo resta dov'è, e la sua cartella con lui.
        left_n = 0
        for p, sig in reversed(copied):
            try:
                live = winfs.stat(p)
                if live is None:
                    continue
                if _sig(live) != sig:
                    left_n += 1
                    continue
                winfs.rmdir(p) if live.is_dir else winfs.unlink(p)
            except OSError:
                left_n += 1
        job.done = job.total
        res["dest"] = dst
        if left_n:
            res["error"] = (f"Copiato in {show(dst)}, ma {left_n} elementi dell'originale non sono "
                            "stati eliminati: controlla e cancellali a mano.")
            self.s.resync(parent(src), force=src)
            self.s.resync(parent(dst), force=dst)
        else:
            res.update(ok=True, note="copiato sull'altro disco")
            self.s.apply_move(src, dst)
            self.s.resync(parent(src))
            self.s.resync(parent(dst))

    @staticmethod
    def _copy(job: Job, src: str, dst: str, is_dir: bool, copied: list, res: dict) -> None:
        stack = [(src, is_dir)]
        while stack:
            p, d = stack.pop()
            if job.cancel.is_set():
                raise Cancelled()
            out = dst + p[len(src):]
            e = winfs.stat(p)
            if e is None or e.is_dir != d or e.is_link or e.cloud:
                raise OSError(f"{show(p)} è cambiato durante la copia")
            copied.append((p, _sig(e)))
            job.current = show(p)
            if d:
                winfs.mkdir(out)
                stack.extend((join(p, k.name), k.is_dir) for k in winfs.list_dir(p))
            else:
                before = job.done

                def progress(n: int, before=before) -> None:
                    job.done = min(before + n, job.total)
                winfs.copy_file(p, out, job.cancel, progress)
                job.done = min(before + e.size, job.total)
