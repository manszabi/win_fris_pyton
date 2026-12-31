"""Szabalyos leallitas egy masik folyamatbol, nevesitett Windows-esemennyel.

Miert kell ez? A ``stop`` parancs korabban egyszeruen megolte a futo peldanyt.
Egy megolt folyamat nem tudja visszaallitani a kijelzot: a jatek kozben
kiadott ``stop``, ``remove`` vagy ujratelepites utan a monitor a jatek
frekvenciajan maradt, a halott tray ikon pedig ott ragadt a talcan.

A futo peldany letrehoz egy nevesitett esemenyt, es egy hatterszalon var ra.
A ``stop`` parancs jelzi az esemenyt, a peldany pedig ugyanugy lep ki, mintha
a tray menujebol kertek volna.

Szandekosan ``ctypes``, nem ``pywin32``: az eltavolitasnak akkor is mukodnie
kell, ha a virtualis kornyezet (es vele a csomagok) mar nincs meg.
"""

from __future__ import annotations

import ctypes
import enum
import functools
import logging
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from . import single_instance

logger = logging.getLogger(__name__)

#: ``Local\`` = csak a sajat bejelentkezesi munkamenetunk peldanyat erjuk el,
#: ugyanugy, ahogy az egypeldany-mutex is munkamenetenkent egy.
STOP_EVENT_NAME = r"Local\RefreshSwitcher-9f2c1d54-stop"

ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5

_EVENT_MODIFY_STATE = 0x0002
_SYNCHRONIZE = 0x00100000
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0
#: Ilyen suruen nezzuk, hogy a leallitott peldany kilepett-e mar.
_POLL_SECONDS = 0.1
#: Egy epp indulo peldanynak ennyi ideje van letrehozni az esemenyt.
_STARTUP_GRACE_SECONDS = 2.0


class StopOutcome(enum.Enum):
    """Mi lett a leallitasi keres sorsa."""

    #: Nem fut peldany ebben a munkamenetben.
    NOT_RUNNING = enum.auto()
    #: Szabalyosan kilepett.
    STOPPED = enum.auto()
    #: Fut, de nem reagal -- vagy egy regi valtozat, ami meg nem ismeri a jelzest.
    NO_RESPONSE = enum.auto()
    #: Emelt (rendszergazdai) joggal fut, ezert innen nem szolithato meg.
    ACCESS_DENIED = enum.auto()


@functools.cache
def _kernel32() -> ctypes.CDLL:
    """A ``kernel32`` a hasznalt fuggvenyek pontos szignaturajaval."""
    if sys.platform != "win32":
        raise OSError("A nevesitett esemenyek csak Windowson erhetok el.")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, flag, dword, name = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, wintypes.LPCWSTR
    signatures = {
        "CreateEventW": (handle, (ctypes.c_void_p, flag, flag, name)),
        "OpenEventW": (handle, (dword, flag, name)),
        "OpenMutexW": (handle, (dword, flag, name)),
        "SetEvent": (flag, (handle,)),
        "ResetEvent": (flag, (handle,)),
        "WaitForSingleObject": (dword, (handle, dword)),
        "CloseHandle": (flag, (handle,)),
    }
    for function_name, (restype, argtypes) in signatures.items():
        function = getattr(kernel32, function_name)
        function.restype = restype
        function.argtypes = argtypes
    return kernel32


def _last_error() -> int:
    """A legutobbi Win32-hibakod (mashol 0: ott csak a tesztek jutnak ide)."""
    if sys.platform == "win32":
        return ctypes.get_last_error()
    return 0


class StopListener:
    """A futo peldany oldala: hatterszalon varja a leallitasi kerest."""

    def __init__(self, on_stop: Callable[[], None]) -> None:
        self._on_stop = on_stop

    def start(self) -> bool:
        """Elinditja a figyelest. ``False``, ha nem lehet (a program attol meg mukodik)."""
        try:
            kernel32 = _kernel32()
        except OSError:
            return False
        handle = kernel32.CreateEventW(None, True, False, STOP_EVENT_NAME)
        if not handle:
            logger.warning("A leallitasi jelzes nem hozhato letre (hibakod: %d).", _last_error())
            return False
        # Ha egy epp befejezodo 'stop' meg nyitva tartja az elozo peldany
        # esemenyet, azt kapjuk meg -- mar jelzett allapotban.
        kernel32.ResetEvent(handle)
        waiter = threading.Thread(
            target=self._wait, args=(kernel32, handle), name="stop-listener", daemon=True
        )
        waiter.start()
        return True

    def _wait(self, kernel32: ctypes.CDLL, handle: int) -> None:
        # Az esemenyt szandekosan nem zarjuk le: igy pontosan addig letezik,
        # amig a folyamat el, es a 'stop' ebbol tudja, hogy tenyleg kileptunk.
        if kernel32.WaitForSingleObject(handle, _INFINITE) == _WAIT_OBJECT_0:
            self._on_stop()


def _open(kernel32: ctypes.CDLL, function_name: str, access: int, name: str) -> tuple[int | None, int]:
    """``(handle, hibakod)``; a sikeresen megnyitott handle-t a hivo zarja le."""
    handle = getattr(kernel32, function_name)(access, False, name)
    return handle, 0 if handle else _last_error()


def _exists(kernel32: ctypes.CDLL, function_name: str, name: str) -> bool:
    handle, error = _open(kernel32, function_name, _SYNCHRONIZE, name)
    if handle:
        kernel32.CloseHandle(handle)
        return True
    # A megtagadott hozzaferes is azt jelenti, hogy letezik.
    return error != ERROR_FILE_NOT_FOUND


def instance_running() -> bool | None:
    """Fut-e peldany ebben a munkamenetben? ``None``, ha nem dontheto el."""
    try:
        kernel32 = _kernel32()
    except OSError:
        return None
    return _exists(kernel32, "OpenMutexW", single_instance.MUTEX_NAME)


def wait_until_running(timeout: float) -> bool | None:
    """Megvarja, hogy egy frissen inditott peldany jelentkezzen. ``None``, ha nem dontheto el."""
    deadline = time.monotonic() + timeout
    while True:
        running = instance_running()
        if running is not False or time.monotonic() >= deadline:
            return running
        time.sleep(_POLL_SECONDS)


def request_stop(timeout: float) -> StopOutcome:
    """Szabalyos kilepest ker a futo peldanytol, es megvarja, hogy a folyamat megszunjon."""
    try:
        kernel32 = _kernel32()
    except OSError:
        return StopOutcome.NOT_RUNNING

    grace_ends = time.monotonic() + _STARTUP_GRACE_SECONDS
    while True:
        handle, error = _open(kernel32, "OpenEventW", _EVENT_MODIFY_STATE, STOP_EVENT_NAME)
        if handle:
            break
        if error == ERROR_ACCESS_DENIED:
            return StopOutcome.ACCESS_DENIED
        if not instance_running():
            return StopOutcome.NOT_RUNNING
        # Fut valami, de nincs esemenye: vagy epp most indul, vagy egy korabbi
        # valtozat, ami meg nem hozza letre.
        if time.monotonic() >= grace_ends:
            return StopOutcome.NO_RESPONSE
        time.sleep(_POLL_SECONDS)
    try:
        kernel32.SetEvent(handle)
    finally:
        kernel32.CloseHandle(handle)

    deadline = time.monotonic() + timeout
    while _exists(kernel32, "OpenEventW", STOP_EVENT_NAME):
        if time.monotonic() >= deadline:
            return StopOutcome.NO_RESPONSE
        time.sleep(_POLL_SECONDS)
    return StopOutcome.STOPPED
