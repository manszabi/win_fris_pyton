"""Futo jatekok felismerese processznev alapjan.

**Prioritas: az eloszor elinditott jatek nyer.** Ha jatek kozben elindul egy
masodik ismert jatek, a frekvencia *nem* valtozik. Amint az elso jatek bezarul,
a sorban kovetkezo (masodikkent inditott) jatek beallitasa lep ervenybe.

Ezt a processz letrehozasi ideje (``create_time``) donti el, nem a felismeres
sorrendje -- igy az eredmeny akkor is helyes, ha a program *kozben* indul el,
amikor mar tobb jatek fut.

**A processzlista egyetlen pillanatkep.** Ez a modul fut a leggyakrabban
(alapbeallitas szerint 5 masodpercenkent), ezert itt szamit a legtobbet a
takarekossag. Windowson a Toolhelp-pillanatkep egyszerre adja az osszes futo
processz azonositojat *es* nevet. Az elozo valtozat a ``psutil`` sajat
gyorsitotarara epitett, ami ket hibat is okozott:

* a psutil 6.0 ota a ``process_iter`` nem veszi eszre, ha egy pid-et ket kor
  kozott mas processz kapott meg: a regi peldanyt adja vissza, a regi inditasi
  idovel. Igy az uj processz a regi nevet "orokolte" -- a jatekot nem ismertuk
  fel, vagy egy mar bezart jatekot futonak lattunk, akar orakig;
* ha egyetlen processz nevenek lekerdezese varatlan hibat adott, az egesz kor
  elszallt, es *egyetlen* jatekot sem ismertunk fel.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import sys
from collections.abc import Mapping
from ctypes import wintypes
from dataclasses import dataclass

import psutil

logger = logging.getLogger(__name__)

#: Ha a processz inditasi ideje nem kerdezheto le, a sor vegere kerul.
_UNKNOWN_START = float("inf")

_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


@dataclass(frozen=True, slots=True)
class GameMatch:
    """Egy felismert, futo jatek."""

    process_name: str  # normalizalt (kisbetus) nev, pl. 'cs2.exe'
    refresh_rate: int
    pid: int = 0
    started_at: float = _UNKNOWN_START

    @property
    def display_name(self) -> str:
        """Megjelenitesre szant nev, ``.exe`` nelkul."""
        return self.process_name[:-4] if self.process_name.endswith(".exe") else self.process_name

    @property
    def priority_key(self) -> tuple[float, int]:
        """Rendezesi kulcs: korabbi inditas elorebb; azonossag eseten a PID dont."""
        return (self.started_at, self.pid)


# -- a futo processzek listaja ----------------------------------------------


class _ProcessEntry32W(ctypes.Structure):
    """A Toolhelp API ``PROCESSENTRY32W`` strukturaja."""

    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    )


@functools.cache
def _toolhelp() -> ctypes.CDLL:
    """A ``kernel32`` a hasznalt fuggvenyek pontos szignaturajaval."""
    if sys.platform != "win32":
        raise OSError("A Toolhelp API csak Windowson erheto el.")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        function = getattr(kernel32, name)
        function.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W))
        function.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _snapshot_processes() -> list[tuple[int, str]]:
    """``(pid, nev)`` parok a Windows pillanatkepebol.

    Nem nyitja meg az egyes processzeket, ezert az emelt joggal futo vagy
    vedett (csalasellenes) jatekok nevet is latja.
    """
    kernel32 = _toolhelp()
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == _INVALID_HANDLE_VALUE:
        raise OSError("Nem keszitheto pillanatkep a futo processzekrol.")
    processes: list[tuple[int, str]] = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            processes.append((int(entry.th32ProcessID), str(entry.szExeFile)))
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return processes


def _psutil_processes() -> list[tuple[int, str]]:
    """``(pid, nev)`` parok a psutil-bol: tartalek, es a nem Windows-os fejleszteshez."""
    processes: list[tuple[int, str]] = []
    for proc in psutil.process_iter():
        try:
            processes.append((proc.pid, proc.name()))
        except (psutil.Error, OSError):
            # Egyetlen processz hibaja nem viheti el az egesz listat.
            continue
    return processes


def list_processes() -> list[tuple[int, str]]:
    """Az osszes futo processz ``(pid, nev)`` parja."""
    if sys.platform == "win32":
        try:
            return _snapshot_processes()
        except OSError:
            logger.debug("A pillanatkep nem sikerult, a psutil listajat hasznalom.", exc_info=True)
    return _psutil_processes()


def process_start_time(pid: int) -> float | None:
    """A processz inditasi ideje; ``None``, ha idokozben kilepett.

    Mindig friss lekerdezes: egy megjegyzett ertek pid-ujrahasznositas utan a
    *regi* processze volna.
    """
    try:
        return float(psutil.Process(pid).create_time())
    except psutil.NoSuchProcess:
        return None
    except (psutil.Error, OSError):
        return _UNKNOWN_START  # nincs jogosultsagunk hozza, de fut


# -- jatekok -----------------------------------------------------------------


def iter_running_games(games: Mapping[str, int]) -> list[GameMatch]:
    """Az osszes futo ismert jatek, inditasi ido szerint novekvo sorrendben."""
    if not games:
        return []

    matches: list[GameMatch] = []
    for pid, raw_name in list_processes():
        name = raw_name.lower()
        rate = games.get(name)
        if rate is None:
            continue
        started_at = process_start_time(pid)
        if started_at is None:
            continue
        matches.append(GameMatch(process_name=name, refresh_rate=rate, pid=pid, started_at=started_at))

    if len(matches) > 1:
        matches.sort(key=lambda match: match.priority_key)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "Tobb jatek fut (%s); az eloszor inditott ervenyes: %s",
                ", ".join(match.process_name for match in matches),
                matches[0].process_name,
            )
    return matches


def find_active_game(games: Mapping[str, int]) -> GameMatch | None:
    """Az *eloszor elinditott* futo jatek, vagy ``None``, ha egyik sem fut."""
    running = iter_running_games(games)
    return running[0] if running else None
