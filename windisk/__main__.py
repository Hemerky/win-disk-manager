"""Avvio: ``python -m windisk``. Apre l'app in una finestra propria (Edge in
modalità applicazione, già presente in Windows 11) o, se manca, nel browser."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

from windisk import __version__, winfs
from windisk.config import APP_NAME, Config, data_dir

IDLE_TICKS = 18        # tre minuti senza pagina aperta (la sospensione del PC non conta)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="windisk", description=f"{APP_NAME} {__version__}")
    ap.add_argument("--port", type=int, default=8775, help="porta dell'interfaccia (default 8775)")
    ap.add_argument("--browser", action="store_true", help="usa il browser predefinito")
    ap.add_argument("--no-window", action="store_true", help="avvia solo il server")
    ap.add_argument("--no-autoscan", action="store_true", help="non leggere i dischi all'avvio")
    ap.add_argument("--root", action="append", default=[], metavar="LETTERA=CARTELLA",
                    help="usa una cartella come se fosse un disco (prova)")
    args = ap.parse_args(argv)
    # nell'eseguibile senza console stdout e stderr non esistono
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        else:
            stream.reconfigure(errors="replace")

    for r in args.root:
        letter, _, folder = r.partition("=")
        if len(letter.strip(":")) != 1 or not os.path.isdir(folder):
            ap.error(f"--root non valido: {r}")
        winfs.ROOTS[letter.strip(":").upper() + ":"] = os.path.realpath(folder)
    if not winfs.NT and not winfs.ROOTS:
        ap.error("questa app funziona su Windows; altrove si può solo provare con --root")

    from windisk.server import App, serve
    os.makedirs(data_dir(), exist_ok=True)
    if not _close_previous():
        _alert("È già aperta e sta completando un'operazione: usa la finestra già aperta.")
        return 1
    app = App(Config(), auto_scan=not args.no_autoscan)
    httpd = serve(app, args.port)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    window: list[subprocess.Popen] = []

    def quit_app() -> None:
        for w in window:
            if w.poll() is None:
                w.terminate()
        httpd.shutdown()
    app.on_quit = quit_app
    _write_instance(port, app.token)
    print(f"{APP_NAME} {__version__}\nInterfaccia: {url}\nDati locali: {data_dir()}\nCtrl+C per chiudere.")
    if not args.no_window:
        threading.Thread(target=_open, args=(url, app, window, args.browser, quit_app),
                         daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if app.session:
            app.session.close()
        httpd.server_close()
        _remove_instance(port)
    return 0


def _busy(app) -> bool:
    return bool(app.session and app.session.ops.busy)


def _open(url: str, app, window: list, browser: bool, quit_app) -> None:
    edge = None if browser else _find_edge()
    started = time.monotonic()
    if edge:
        try:
            window.append(subprocess.Popen([
                edge, f"--app={url}", f"--user-data-dir={os.path.join(data_dir(), 'finestra')}",
                "--window-size=1280,820", "--no-first-run", "--no-default-browser-check",
                "--disable-background-mode", "--disable-sync", "--disable-extensions"]))
        except OSError:
            edge = None
    if not edge:
        webbrowser.open(url)
    idle = 0
    seen = app.last_seen
    while True:
        time.sleep(1 if window else 10)
        if window and window[0].poll() is not None:
            if time.monotonic() - started < 5:
                window.clear()          # passata a un altro processo di Edge: vale l'inattività
                continue
            while _busy(app):           # finestra chiusa a metà lavoro: prima si finisce
                time.sleep(0.5)
            return quit_app()
        if not window:
            idle = 0 if app.last_seen != seen or _busy(app) else idle + 1
            seen = app.last_seen
            if idle >= IDLE_TICKS:
                return quit_app()


def _find_edge() -> str | None:
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        p = os.path.join(os.environ.get(var) or "", "Microsoft", "Edge", "Application", "msedge.exe")
        if os.environ.get(var) and os.path.isfile(p):
            return p
    return None


def _alert(msg: str) -> None:
    print(msg)
    if winfs.NT:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 0x40)


# ------------------------------------------------------------ una copia alla volta

def _instance_path() -> str:
    return os.path.join(data_dir(), "instance.json")


def _write_instance(port: int, token: str) -> None:
    with open(_instance_path(), "w", encoding="utf-8") as f:
        json.dump({"port": port, "token": token}, f)


def _remove_instance(port: int) -> None:
    try:
        with open(_instance_path(), encoding="utf-8") as f:
            mine = json.load(f).get("port") == port
        if mine:
            os.remove(_instance_path())
    except (OSError, ValueError):
        pass


def _close_previous() -> bool:
    """Chiude una copia già aperta. False se sta lavorando e non può chiudersi."""
    try:
        with open(_instance_path(), encoding="utf-8") as f:
            info = json.load(f)
        url, token = f"http://127.0.0.1:{int(info['port'])}", str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(urllib.request.Request(url + "/api/quit", data=b"{}",
                                           headers={"X-Token": token}), timeout=3).read()
    except urllib.error.HTTPError as e:
        return e.code != 409
    except OSError:
        return True             # non c'è più nessuno
    for _ in range(30):
        time.sleep(0.2)
        try:
            opener.open(url + "/", timeout=1).read()
        except OSError:
            break
    return True


if __name__ == "__main__":
    sys.exit(main())
