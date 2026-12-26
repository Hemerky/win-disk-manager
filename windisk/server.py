"""Server HTTP locale (solo 127.0.0.1) che serve l'interfaccia e le API JSON.

Sicurezza: ogni chiamata /api richiede l'intestazione ``X-Token`` col token
generato all'avvio e inserito nella pagina. Un sito aperto nel browser non può
leggerlo (same-origin policy) e quindi non può ordinare cancellazioni.
L'intestazione Host viene controllata contro il DNS rebinding.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from . import __version__, winfs
from .config import APP_NAME, Config
from .session import Session
from .winfs import normpath

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
          "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}


class App:
    def __init__(self, cfg: Config, auto_scan: bool = True):
        self.cfg = cfg
        self.token = secrets.token_urlsafe(24)
        self.on_quit = None
        self.auto_scan = auto_scan
        self.last_seen = time.monotonic()
        self.lock = threading.Lock()
        # primo avvio: nessuna sessione, si scelgono i dischi
        self.session: Optional[Session] = Session(cfg, auto_scan) if cfg["drives"] else None

    def choose(self, drives: list[str]) -> None:
        ready = {d.letter for d in winfs.drives()}
        picked = sorted({d for d in drives if d in ready})
        if not picked:
            raise ValueError("Scegli almeno un disco.")
        with self.lock:
            if self.session and self.session.ops.busy:
                raise ValueError("C'è un'operazione in corso: attendi che finisca.")
            if self.session:
                self.session.close()
            self.cfg["drives"] = picked
            self.cfg.save()
            self.session = Session(self.cfg, self.auto_scan)

    def state(self) -> dict:
        s = self.session
        return {"app": APP_NAME, "version": __version__, "pc": winfs.pc_name(), "os": winfs.os_name(),
                "session": s.status() if s else None,
                "settings": {k: self.cfg[k] for k in ("exclude", "recycle", "workers")}}


def make_handler(app: App, port_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = "WinDiskManager"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # silenzioso
            pass

        def _host_ok(self) -> bool:
            p = port_ref.get("port")
            return (self.headers.get("Host") or "").lower() in (f"127.0.0.1:{p}", f"localhost:{p}")

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode("ascii"), "application/json")

        def _err(self, msg: str, code: int = 400) -> None:
            self._json({"error": msg}, code)

        def _auth(self) -> bool:
            if not self._host_ok():
                self._err("Host non consentito", 403)
                return False
            if not secrets.compare_digest((self.headers.get("X-Token") or "").encode("latin-1"),
                                          app.token.encode()):
                self._err("Token mancante o non valido", 403)
                return False
            app.last_seen = time.monotonic()
            return True

        # ------------------------------------------------------- GET
        def do_GET(self):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                return self._static(url.path)
            if not self._auth():
                return
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/api/state":
                    return self._json(app.state())
                if url.path == "/api/drives":
                    return self._json({"drives": [d.to_dict() for d in winfs.drives()],
                                       "chosen": app.cfg["drives"]})
                s = app.session
                if s is None:
                    return self._err("Scegli prima i dischi", 409)
                if url.path == "/api/list":
                    return self._json(s.listing(q.get("path", "/")))
                if url.path == "/api/residues":
                    return self._json({"residues": s.residues})
                if url.path == "/api/programs":
                    return self._json(s.programs())
                if url.path == "/api/bigfiles":
                    return self._json({"files": s.big_files()})
                if url.path == "/api/job":
                    job = s.ops.job(q.get("id", ""))
                    return self._json(job.to_dict()) if job else self._err("Operazione sconosciuta", 404)
                if url.path == "/api/scan_errors":
                    return self._json({"errors": s.scanner.walker.errors if s.scanner else []})
                return self._err("Not found", 404)
            except Exception as e:  # noqa: BLE001
                return self._err(f"Errore interno: {e}", 500)

        # ------------------------------------------------------- POST
        def do_POST(self):
            # il corpo va letto sempre, altrimenti resta nella connessione riusata
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 4_000_000:
                self.close_connection = True
                return self._err("Richiesta non valida")
            raw = self.rfile.read(n)
            if not self._auth():
                return
            try:
                b = json.loads(raw or b"{}")
                if not isinstance(b, dict):
                    raise ValueError
            except ValueError:
                return self._err("Richiesta non valida")
            path = urlparse(self.path).path
            try:
                return self._post(path, b)
            except ValueError as e:
                return self._err(str(e))
            except OSError as e:
                return self._err(winfs.explain(e))
            except Exception as e:  # noqa: BLE001
                return self._err(f"Errore: {e}", 500)

        def _post(self, path: str, b: dict):
            if path == "/api/quit":     # da una nuova copia dell'app che si sta avviando
                if app.session and app.session.ops.busy:
                    return self._err("Operazione in corso", 409)
                if app.on_quit:
                    threading.Timer(0.3, app.on_quit).start()
                return self._json({"ok": True})
            if path == "/api/choose":
                app.choose([str(d) for d in b.get("drives") or []])
                return self._json(app.state())
            if path == "/api/settings":
                if "exclude" in b:
                    app.cfg["exclude"] = [str(x).strip() for x in b["exclude"] if str(x).strip()]
                if "recycle" in b:
                    app.cfg["recycle"] = bool(b["recycle"])
                if "workers" in b:
                    app.cfg["workers"] = max(1, min(int(b["workers"]), 32))
                app.cfg.save()
                return self._json(app.state())
            if path == "/api/open":
                if b.get("target") in winfs.SHELL_TARGETS:
                    winfs.open_target(b["target"])
                else:
                    p = normpath(str(b.get("path") or ""))
                    if winfs.stat(p) is None:
                        raise ValueError("L'elemento non esiste più.")
                    winfs.reveal(p)
                return self._json({"ok": True})
            s = app.session
            if s is None:
                return self._err("Scegli prima i dischi", 409)
            if path == "/api/scan":
                s.cancel_scan() if b.get("action") == "cancel" else s.start_scan()
                return self._json(app.state())
            if path == "/api/refresh":
                return self._json(s.refresh_path(str(b.get("path", "/"))))
            if path == "/api/prepare":
                return self._json(s.ops.prepare(
                    str(b.get("action")), list(b.get("paths") or []), dest=str(b.get("dest") or ""),
                    new_name=str(b.get("new_name") or ""), contents=b.get("contents") is True))
            if path == "/api/execute":
                return self._json(s.ops.execute(str(b.get("plan_id")), str(b.get("typed") or ""),
                                                permanent=b.get("permanent") is True).to_dict())
            if path == "/api/job/cancel":
                job = s.ops.job(str(b.get("id")))
                if job:
                    job.cancel.set()
                return self._json({"ok": True})
            return self._err("Not found", 404)

        # ------------------------------------------------------- pagina
        def _static(self, path: str):
            if not self._host_ok():
                return self._send(403, b"Host non consentito", "text/plain")
            if path not in STATIC:
                return self._send(404, b"not found", "text/plain")
            name, ctype = STATIC[path]
            with open(os.path.join(STATIC_DIR, name), "rb") as f:
                data = f.read()
            if name == "index.html":
                data = data.replace(b"__TOKEN__", app.token.encode())
                data = data.replace(b"__VERSION__", __version__.encode())
            return self._send(200, data, ctype)

    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # su Windows SO_REUSEADDR lascerebbe aprire una porta già in uso
    allow_reuse_address = os.name != "nt"


def serve(app: App, port: int = 8775) -> ThreadingHTTPServer:
    ref: dict = {}
    for p in range(port, port + 20):
        try:
            httpd = _Server(("127.0.0.1", p), make_handler(app, ref))
            ref["port"] = httpd.server_address[1]
            return httpd
        except OSError:
            continue
    raise OSError(f"Nessuna porta libera tra {port} e {port + 19}")
