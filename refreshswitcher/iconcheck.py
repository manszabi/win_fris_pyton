"""Ott van-e *tenylegesen* a tray ikon a talcan?

A ``pystray`` nem nezi meg, mit valaszol a Windows, amikor kiteszi az ikont.
Pedig a ``Shell_NotifyIcon`` epp a bejelentkezes utani pillanatokban --
amikor az utemezett feladat inditja a programot -- gyakran sikertelen: az
Explorer meg nem allt fel, vagy tul elfoglalt a valaszhoz. A program ilyenkor
azt hitte, hogy az ikon kint van, a felhasznalo pedig sosem latta.

A Microsoft ajanlott eljarasa ugyanaz, amit itt teszunk: egy artalmatlan
modositassal (``NIM_MODIFY``) megkerdezzuk, ismeri-e a talca az ikonunkat, es
ha nem, ujra kitesszuk.

A pystray belso neveit hasznaljuk, ezert minden lepes vedett: ismeretlen
valtozat eseten a valasz ``None`` ("nem tudni"), es a program a regi modon,
ellenorzes nelkul mukodik tovabb.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_last_call = threading.local()


def _remember(result: Any, _function: Any, _arguments: Any) -> Any:
    """``ctypes`` errcheck: eltarolja a hivas eredmenyet, amit a pystray eldobna."""
    _last_call.ok = bool(result)
    return result


def is_on_tray(icon: Any) -> bool | None:
    """Ismeri-e a talca az ikont? ``None``, ha nem dontheto el."""
    try:
        from pystray._util import win32

        if not icon._hwnd:
            return None
        win32.Shell_NotifyIcon.errcheck = _remember
        _last_call.ok = None
        # NIM_MODIFY a jelenlegi cimmel: a lathato ikonon nem valtoztat semmit.
        icon._update_title()
        result: bool | None = _last_call.ok
    except Exception:  # nem Windows, vagy ismeretlen pystray valtozat
        logger.debug("A tray ikon meglete nem ellenorizheto.", exc_info=True)
        return None
    return result
