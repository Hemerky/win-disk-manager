"""Accesso ai dischi di Windows.

Percorsi: l'app usa ovunque percorsi "virtuali" con una sola radice, come
``/C:/Users/Mario`` (``/`` è "Questo PC"). ``real()`` li traduce nel percorso
vero (con il prefisso ``\\\\?\\``, così non c'è il limite di 260 caratteri) e
``show()`` in quello da mostrare (``C:\\Users\\Mario``).

``ROOTS`` permette di far passare una cartella qualsiasi per un disco
(``--root C=CARTELLA``): serve ai test e a provare l'app senza rischi.
"""

from __future__ import annotations

import ctypes
import errno
import functools
import os
import re
import shutil
import stat as statmod
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, Optional

NT = os.name == "nt"
ROOTS: dict[str, str] = {}

ATTR_SPARSE = 0x200
ATTR_REPARSE = 0x400
ATTR_COMPRESSED = 0x800
ATTR_OFFLINE = 0x1000
ATTR_RECALL_OPEN = 0x40000
ATTR_RECALL_DATA = 0x400000
TAG_SURROGATE = 0x20000000      # link simbolici, junction, dischi montati in una cartella

DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3

BIG_FILE = 50 * 1024 * 1024


# ------------------------------------------------------------ percorsi

def normpath(p: str) -> str:
    """Accetta ``/C:/x``, ``C:/x`` e ``C:\\x``; risolve ``.`` e ``..``."""
    out: list[str] = []
    for part in (p or "").replace("\\", "/").split("/"):
        if part in ("", ".", "?"):
            continue
        if part == "..":
            if out:
                out.pop()
            continue
        out.append(part)
    if out and re.fullmatch(r"[A-Za-z]:", out[0]):
        out[0] = out[0].upper()
    return "/" + "/".join(out)


def join(parent: str, name: str) -> str:
    return parent.rstrip("/") + "/" + name


def parent(p: str) -> str:
    return p.rsplit("/", 1)[0] or "/"


def base(p: str) -> str:
    return p.rsplit("/", 1)[1]


def drive_of(p: str) -> str:
    return p.strip("/").split("/", 1)[0]


def show(p: str) -> str:
    if p == "/":
        return "Questo PC"
    s = p.strip("/").replace("/", "\\")
    return s + "\\" if len(s) == 2 else s


def real(p: str, extended: bool = True) -> str:
    parts = p.strip("/").split("/")
    if not re.fullmatch(r"[A-Z]:", parts[0]):
        raise OSError(errno.ENOENT, "Percorso non valido", p)
    if parts[0] in ROOTS:
        s = os.path.join(ROOTS[parts[0]], *parts[1:])
    elif not NT:
        raise OSError(errno.ENOENT, "Disco non trovato", p)
    else:
        s = parts[0] + "\\" + "\\".join(parts[1:])
    if NT and extended and not s.startswith("\\\\?\\"):
        s = "\\\\?\\" + (os.path.abspath(s) if parts[0] in ROOTS else s)
    return s


def virtual(path: str) -> Optional[str]:
    """Percorso vero → virtuale. None se non sta su un disco con lettera."""
    if not path:
        return None
    path = os.path.expandvars(path.strip().strip('"'))
    if path.startswith("\\\\?\\"):
        path = path[4:]
    for d, root in ROOTS.items():
        a, r = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
        if a == r or a.startswith(r + os.sep):
            return normpath("/" + d + "/" + os.path.abspath(path)[len(r):])
    if re.match(r"^[A-Za-z]:([\\/]|$)", path):
        return normpath(path)
    return None


def canonical(p: str) -> Optional[str]:
    """Segue junction e nomi corti (PROGRA~1) nella cartella che contiene
    ``p``: le protezioni devono valere per il posto vero, non per un'altra
    strada che ci porta. L'ultimo pezzo non viene seguito."""
    if p.count("/") < 2:
        return p
    v = virtual(os.path.realpath(real(parent(p), extended=False)))
    if v is None:
        return None
    # il nome vero dell'ultimo pezzo (maiuscole e nomi corti compresi)
    name = base(p)
    if NT:
        buf = ctypes.create_unicode_buffer(32768)
        full = real(join(v, name))
        if ctypes.windll.kernel32.GetLongPathNameW(full, buf, 32768):  # type: ignore[attr-defined]
            name = buf.value.rstrip("\\").rsplit("\\", 1)[-1]
    return join(v, name)


# ------------------------------------------------------------ lettura

@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int = 0             # dimensione dichiarata (quella che si legge o si copia)
    mtime: int = 0
    is_link: bool = False
    cloud: bool = False       # solo su OneDrive: sul disco non occupa spazio
    disk: int = 0             # spazio occupato davvero (file sparse o compressi: meno di size)


@functools.lru_cache(maxsize=None)
def _compressed_size():
    k = ctypes.WinDLL("kernel32", use_last_error=True)            # type: ignore[attr-defined]
    fn = k.GetCompressedFileSizeW
    fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
    fn.restype = ctypes.c_uint32
    return fn


def allocated(path: str, size: int) -> int:
    """Spazio occupato da un file di ``size`` byte (percorso vero). I dischi
    virtuali possono dichiarare 512 GB e occuparne pochi. Se Windows non
    risponde (file di sistema in uso) vale la dimensione dichiarata."""
    if not NT:
        return size
    high = ctypes.c_uint32(0)
    ctypes.set_last_error(0)
    low = _compressed_size()(path, ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        return size
    return min(size, (high.value << 32) | low)


def _entry(name: str, st: os.stat_result, path: str) -> Entry:
    attrs = getattr(st, "st_file_attributes", 0)
    tag = getattr(st, "st_reparse_tag", 0)
    link = statmod.S_ISLNK(st.st_mode) or bool(attrs & ATTR_REPARSE and tag & TAG_SURROGATE)
    is_dir = not link and statmod.S_ISDIR(st.st_mode)
    cloud = not is_dir and not link and bool(
        attrs & (ATTR_OFFLINE | ATTR_RECALL_OPEN | ATTR_RECALL_DATA))
    size = 0 if is_dir or link or cloud else st.st_size
    # La domanda in più a Windows si fa solo dove può cambiare qualcosa: file
    # sparse o compressi, e file grandi (alcune compressioni non sono segnalate).
    disk = size
    if size and (attrs & (ATTR_SPARSE | ATTR_COMPRESSED) or size >= BIG_FILE):
        disk = allocated(path, size)
    return Entry(name, is_dir, size, int(st.st_mtime), link, cloud, disk)


def list_dir(p: str) -> list[Entry]:
    out = []
    with os.scandir(real(p)) as it:
        for de in it:
            try:
                out.append(_entry(de.name, de.stat(follow_symlinks=False), de.path))
            except OSError:
                continue        # sparito mentre si leggeva
    return out


def stat(p: str) -> Optional[Entry]:
    """Stato reale di un elemento, o None se non esiste."""
    try:
        return _entry(base(p), os.lstat(real(p)), real(p))
    except (FileNotFoundError, NotADirectoryError):
        return None


def explain(e: OSError) -> str:
    code = getattr(e, "winerror", None)
    if code in (32, 33):
        return "in uso da un altro programma: chiudilo e riprova"
    if code == 5 or e.errno in (errno.EACCES, errno.EPERM):
        return "accesso negato: servono i permessi di amministratore, o il file è in uso"
    if code in (2, 3) or e.errno == errno.ENOENT:
        return "non esiste più"
    if code in (39, 112) or e.errno == errno.ENOSPC:
        return "spazio insufficiente sul disco"
    if code == 21:
        return "il disco non è pronto"
    return (e.strerror or str(e)).strip()


# ------------------------------------------------------------ unità

@dataclass
class Drive:
    letter: str
    label: str
    kind: str                 # fixed | removable
    total: int
    free: int

    def to_dict(self) -> dict:
        return {"letter": self.letter, "path": "/" + self.letter, "label": self.label,
                "kind": self.kind, "total": self.total, "free": self.free}


def _k32():
    k = ctypes.windll.kernel32                                    # type: ignore[attr-defined]
    k.SetErrorMode(1)         # niente finestre "inserire un disco"
    return k


def drives() -> list[Drive]:
    """Dischi interni e USB pronti all'uso (esclusi rete e CD)."""
    out = []
    if ROOTS:
        for d, root in sorted(ROOTS.items()):
            u = shutil.disk_usage(root)
            out.append(Drive(d, f"Disco di prova ({d})", "fixed", u.total, u.free))
        return out
    if not NT:
        return out
    k = _k32()
    mask = k.GetLogicalDrives()
    for i in range(26):
        if not mask >> i & 1:
            continue
        d = chr(65 + i) + ":"
        kind = k.GetDriveTypeW(d + "\\")
        if kind not in (DRIVE_FIXED, DRIVE_REMOVABLE):
            continue
        name = ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(d + "\\", name, 261, None, None, None, None, 0):
            continue            # lettore di schede vuoto, disco bloccato…
        try:
            u = shutil.disk_usage(d + "\\")
        except OSError:
            continue
        default = "Disco locale" if kind == DRIVE_FIXED else "Unità USB"
        out.append(Drive(d, f"{name.value or default} ({d})",
                         "fixed" if kind == DRIVE_FIXED else "removable", u.total, u.free))
    return out


def pc_name() -> str:
    return os.environ.get("COMPUTERNAME") or "Questo PC"


def os_name() -> str:
    if not NT:
        return "modalità di prova"
    import sys
    v = sys.getwindowsversion()                                    # type: ignore[attr-defined]
    return "Windows 11" if v.build >= 22000 else f"Windows {v.major}"


# ------------------------------------------------------------ cartelle note

@dataclass
class Places:
    windows: str
    program_files: list[str]
    program_data: str
    profile: str
    local: str
    roaming: str
    temp: str
    known: list[str]          # Desktop, Documenti, Download… (anche se spostate)
    downloads: str
    onedrive: list[str]


def places() -> Places:
    fake = bool(ROOTS) or not NT

    def env(name: str, default: str) -> str:
        return (None if fake else virtual(os.environ.get(name, ""))) or default

    prof = "/C:/Users/Utente"
    if fake:
        try:
            users = [e.name for e in list_dir("/C:/Users") if e.is_dir and e.name != "Public"]
            prof = "/C:/Users/" + sorted(users)[0]
        except (OSError, IndexError):
            pass
    prof = env("USERPROFILE", prof)
    local = env("LOCALAPPDATA", prof + "/AppData/Local")
    pf = [env("ProgramW6432", "/C:/Program Files"), env("ProgramFiles", "/C:/Program Files"),
          env("ProgramFiles(x86)", "/C:/Program Files (x86)")]
    downloads = prof + "/Downloads"
    known = [prof + "/" + n for n in
             ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")]
    if not fake:
        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        for name, value in reg_values("HKCU", key).items():
            v = virtual(str(value))
            if v and v.count("/") > 1:
                known.append(v)
                if name.upper() == "{374DE290-123F-4565-9164-39C4925E467B}":
                    downloads = v
    od = [v for v in (None if fake else virtual(os.environ.get(n, ""))
                      for n in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")) if v]
    # %TEMP% può essere un nome corto (C:\Users\MARIOR~1\…)
    temp = env("TEMP", local + "/Temp")
    try:
        temp = canonical(temp) or temp
    except OSError:
        pass
    return Places(windows=env("SystemRoot", "/C:/Windows"),
                  program_files=list(dict.fromkeys(pf)),
                  program_data=env("ProgramData", "/C:/ProgramData"),
                  profile=prof, local=local, roaming=env("APPDATA", prof + "/AppData/Roaming"),
                  temp=temp, known=list(dict.fromkeys(known)), downloads=downloads,
                  onedrive=list(dict.fromkeys(od or [prof + "/OneDrive"])))


# ------------------------------------------------------------ registro

def _hive(name: str):
    import winreg
    return {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}[name]


def reg_values(hive: str, key: str, wow32: bool = False) -> dict:
    if not NT:
        return {}
    import winreg
    out: dict = {}
    flag = winreg.KEY_WOW64_32KEY if wow32 else winreg.KEY_WOW64_64KEY
    try:
        with winreg.OpenKey(_hive(hive), key, 0, winreg.KEY_READ | flag) as h:
            for i in range(winreg.QueryInfoKey(h)[1]):
                n, v, _ = winreg.EnumValue(h, i)
                out[n] = v
    except OSError:
        pass
    return out


def reg_subkeys(hive: str, key: str, wow32: bool = False) -> list[str]:
    if not NT:
        return []
    import winreg
    flag = winreg.KEY_WOW64_32KEY if wow32 else winreg.KEY_WOW64_64KEY
    try:
        with winreg.OpenKey(_hive(hive), key, 0, winreg.KEY_READ | flag) as h:
            return [winreg.EnumKey(h, i) for i in range(winreg.QueryInfoKey(h)[0])]
    except OSError:
        return []


# ------------------------------------------------------------ Cestino

def can_recycle(p: str) -> bool:
    """Il Cestino c'è solo sui dischi interni: su USB Windows elimina subito."""
    if not NT:
        return False
    return _k32().GetDriveTypeW(real(p, extended=False)[:2] + "\\") == DRIVE_FIXED


def recycle(p: str) -> None:
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    path = real(p, extended=False)
    if len(path) >= 260:
        raise OSError(errno.ENAMETOOLONG, "percorso troppo lungo per il Cestino: "
                                          "scegli l'eliminazione definitiva")
    src = ctypes.create_unicode_buffer(path + "\0\0")
    # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING. L'ultimo
    # fa chiedere conferma a Windows se l'elemento non entra nel Cestino: senza,
    # verrebbe eliminato per sempre in silenzio.
    op = SHFILEOPSTRUCTW(None, 3, ctypes.addressof(src), None,
                         0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    ole = ctypes.windll.ole32                                       # type: ignore[attr-defined]
    init = ole.CoInitialize(None)
    try:
        r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))  # type: ignore[attr-defined]
    finally:
        if init >= 0:
            ole.CoUninitialize()
    if os.path.lexists(real(p)):
        if op.fAnyOperationsAborted:
            raise OSError(errno.ECANCELED, "non spostato nel Cestino")
        raise OSError(errno.EACCES, "Windows non è riuscito a spostarlo nel Cestino: "
                                    f"forse è in uso o servono altri permessi (codice {r:#x})")


# ------------------------------------------------------------ modifiche

def unlink(p: str) -> None:
    """Elimina un file o un collegamento (mai ciò a cui il collegamento punta)."""
    path = real(p)
    try:
        os.unlink(path)
    except PermissionError:
        st = os.lstat(path)
        if not NT or not getattr(st, "st_file_attributes", 0) & 1:
            raise
        os.chmod(path, statmod.S_IWRITE)          # file di sola lettura
        os.unlink(path)


def rmdir(p: str) -> None:
    path = real(p)
    try:
        os.rmdir(path)
    except PermissionError:
        if not NT:
            raise
        os.chmod(path, statmod.S_IWRITE)
        os.rmdir(path)


def rename(src: str, dst: str) -> None:
    s, d = real(src), real(dst)
    if os.path.lexists(d) and not os.path.samefile(s, d):
        raise FileExistsError(errno.EEXIST, "esiste già un elemento con questo nome")
    os.rename(s, d)


def is_cross_device(e: OSError) -> bool:
    return getattr(e, "winerror", None) == 17 or e.errno == errno.EXDEV


class Cancelled(Exception):
    pass


def copy_file(src: str, dst: str, stop: threading.Event,
              progress: Callable[[int], None]) -> None:
    """Copia un file; ``progress`` riceve i byte copiati finora."""
    s, d = real(src), real(dst)
    if NT:
        # CopyFileEx conserva anche attributi, date e flussi alternativi
        from ctypes import wintypes as w
        cb_t = ctypes.WINFUNCTYPE(w.DWORD, w.LARGE_INTEGER, w.LARGE_INTEGER, w.LARGE_INTEGER,
                                  w.LARGE_INTEGER, w.DWORD, w.DWORD, w.HANDLE, w.HANDLE, w.LPVOID)

        def cb(_total, done, _ss, _sd, _n, _why, _h1, _h2, _data):
            progress(done)
            return 1 if stop.is_set() else 0      # PROGRESS_CANCEL / CONTINUE
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = k.CopyFileExW
        fn.argtypes = [w.LPCWSTR, w.LPCWSTR, cb_t, w.LPVOID, w.LPVOID, w.DWORD]
        fn.restype = w.BOOL
        if not fn(s, d, cb_t(cb), None, None, 1):  # 1 = non sovrascrivere
            if stop.is_set():
                raise Cancelled()
            raise ctypes.WinError(ctypes.get_last_error())
        return
    with open(s, "rb") as fi, open(d, "xb") as fo:
        done = 0
        while chunk := fi.read(1 << 22):
            if stop.is_set():
                raise Cancelled()
            fo.write(chunk)
            done += len(chunk)
            progress(done)
    shutil.copystat(s, d)


def mkdir(p: str) -> None:
    os.mkdir(real(p))


# ------------------------------------------------------------ apri in Windows

SHELL_TARGETS = {
    "apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storagesense",
    "recyclebin": "shell:RecycleBinFolder",
}


def reveal(p: str) -> None:
    """Mostra l'elemento in Esplora file (non apre e non esegue mai il file)."""
    if not NT:
        raise OSError(errno.ENOSYS, "Disponibile solo su Windows")
    path = real(p, extended=False)
    arg = f'"{path}"' if p.count("/") < 2 else f'/select,"{path}"'
    subprocess.Popen("explorer.exe " + arg)


def open_target(name: str) -> None:
    if not NT:
        raise OSError(errno.ENOSYS, "Disponibile solo su Windows")
    os.startfile(SHELL_TARGETS[name])                               # type: ignore[attr-defined]
