"""Cosa si può toccare e cosa no. Livelli: ok, warn (parola di conferma), blocked."""

from __future__ import annotations

import re
from typing import Iterable, Optional

from .winfs import Places

OK = {"level": "ok", "reason": ""}

# Nella radice di qualsiasi disco.
ROOT_BLOCKED = {
    "$recycle.bin", "system volume information", "recovery", "boot", "efi", "$winreagent",
    "$windows.~bt", "$windows.~ws", "$sysreset", "windows.old", "config.msi", "msocache",
    "documents and settings", "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr",
    "bootnxt", "boot.ini", "dumpstack.log", "dumpstack.log.tmp", "windowsapps",
}
RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\.|$)", re.IGNORECASE)


def _blocked(reason: str) -> dict:
    return {"level": "blocked", "reason": reason}


def _warn(reason: str) -> dict:
    return {"level": "warn", "reason": reason}


def _parents(p: str):
    while p.count("/") > 1:
        p = p.rsplit("/", 1)[0]
        yield p


class Rules:
    def __init__(self, pl: Places, installs: Optional[dict[str, str]] = None):
        low = str.casefold
        self.win = low(pl.windows)
        self.pf = [low(p) for p in pl.program_files]
        self.pdata = low(pl.program_data)
        appdata = [low(pl.local), low(pl.roaming), low(pl.profile) + "/appdata"]
        self.appdata = appdata
        self.temps = {low(pl.temp), self.win + "/temp"}
        self.onedrive = [low(p) for p in pl.onedrive]
        # protette con tutto il contenuto
        self.trees = {self.win, self.pdata + "/microsoft", self.pdata + "/package cache"}
        for p in self.pf:
            self.trees |= {p + "/windowsapps", p + "/modifiablewindowsapps", p + "/common files"}
        # protetta solo la cartella: quello che c'è dentro si può toccare
        self.exact = {*self.pf, self.pdata, low(pl.profile), *appdata, *self.temps,
                      low(pl.local) + "/microsoft", low(pl.roaming) + "/microsoft",
                      low(pl.local) + "/packages", low(pl.local) + "/programs",
                      low(pl.profile) + "/appdata/locallow",
                      *(low(p) for p in pl.known), *self.onedrive}
        self.above = {a for p in self.trees | self.exact for a in _parents(p)}
        self.installs = {low(p): n for p, n in (installs or {}).items()}
        self.above_installs: dict[str, str] = {}
        for p, n in self.installs.items():
            for a in _parents(p):
                self.above_installs.setdefault(a, n)

    @staticmethod
    def _under(p: str, roots: Iterable[str]) -> bool:
        return any(p == r or p.startswith(r + "/") for r in roots)

    def check(self, path: str) -> dict:
        p = path.casefold()
        depth = 0 if p == "/" else p.count("/")
        if depth <= 1:
            return _blocked("Un disco intero non può essere modificato.")
        parts = p.split("/")
        if parts[2] in ROOT_BLOCKED:
            return _blocked("File o cartella di Windows: protetto.")
        for t in self.temps:
            if p.startswith(t + "/"):
                return OK
        if self._under(p, self.trees) or any(p.startswith(x + "/windows ") for x in self.pf):
            return _blocked("Cartella di sistema di Windows: modificarla può impedire l'avvio "
                            "del PC o dei programmi.")
        if p in self.exact or p in self.above or re.fullmatch(r"/[a-z]:/users(/[^/]+)?", p):
            return _blocked("Cartella principale di Windows o del tuo profilo: non modificabile. "
                            "Puoi aprirla e agire sul contenuto.")
        if re.fullmatch(r"/[a-z]:/users/[^/]+/ntuser\..*", p):
            return _blocked("Registro del profilo utente: protetto.")
        for a in [p, *_parents(p)]:
            if a in self.installs:
                return _warn(f"Fa parte di «{self.installs[a]}», che risulta installato. Per toglierlo "
                             "disinstallalo: eliminando la cartella restano voci e collegamenti rotti.")
        if p in self.above_installs:
            return _warn(f"Contiene programmi installati (es. «{self.above_installs[p]}»): "
                         "senza questa cartella smettono di funzionare.")
        if self._under(p, self.pf):
            return _warn("Cartella di un programma. Se è installato, disinstallalo da "
                         "Impostazioni → App invece di eliminare i file.")
        if self._under(p, [self.pdata, *self.appdata]) or \
                re.match(r"/[a-z]:/users/[^/]+/appdata/", p):
            return _warn("Dati e impostazioni dei programmi: il programma che li usa potrebbe "
                         "perdere configurazione o contenuti.")
        if self._under(p, self.onedrive):
            return _warn("È dentro OneDrive: la modifica vale anche sul cloud e sugli altri "
                         "dispositivi collegati.")
        return OK


def valid_name(name: str) -> Optional[str]:
    if not name or not name.strip() or name in (".", ".."):
        return "Nome vuoto o non valido."
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        return 'Il nome non può contenere < > : " / \\ | ? *'
    if name != name.strip() or name.endswith("."):
        return "Il nome non può iniziare con uno spazio, né finire con uno spazio o un punto."
    if RESERVED.match(name):
        return "Nome riservato a Windows (CON, NUL, COM1…)."
    if len(name.encode("utf-16-le", "surrogatepass")) // 2 > 255:
        return "Nome troppo lungo (massimo 255 caratteri)."
    return None
