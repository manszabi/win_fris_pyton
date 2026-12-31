"""Fajl utvonalak feloldasa - PyInstaller (frozen) es normal futtatas eseten is."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "RefreshSwitcher"

CONFIG_FILENAME = "config.json"
LOG_FILENAME = "refreshswitcher.log"


#: Ide telepit a pip. Az itteni fajlok a csomage: egy frissites torolhetne oket.
_PACKAGE_DIRS = frozenset({"site-packages", "dist-packages"})


def user_data_dir() -> Path:
    """Irhato per-user mappa (%LOCALAPPDATA%\\RefreshSwitcher) tartalek fajloknak."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / f".{APP_NAME.lower()}"


def app_dir() -> Path:
    """Az exe (frozen) vagy a csomag szuloje (fejlesztoi futtatas) melletti mappa.

    PyInstaller ``--onefile`` eseten ``sys.executable`` az ideiglenes kicsomagolo
    mappa helyett a *valodi* exe helyet adja vissza, ezert a config es a log
    az exe mellett keresendo -- ez teszi lehetove a beallitasok szerkeszteset.

    ``pip install`` utan a csomag a ``site-packages`` mappaban van; oda nem
    tehetunk beallitast es naplot, ezert ilyenkor a felhasznalo sajat mappaja jon.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    root = Path(__file__).resolve().parent.parent
    return user_data_dir() if root.name.lower() in _PACKAGE_DIRS else root


def config_path() -> Path:
    """A config.json helye. A ``REFRESHSWITCHER_CONFIG`` env valtozo felulirja.

    Ha a program mellett nincs config, de a felhasznalo sajat mappajaban van
    (mert a program mappaja nem irhato, lasd :func:`fallback_config_path`),
    akkor az az ervenyes.
    """
    override = os.environ.get("REFRESHSWITCHER_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    primary = app_dir() / CONFIG_FILENAME
    fallback = fallback_config_path()
    return fallback if fallback.is_file() and not primary.is_file() else primary


def fallback_config_path() -> Path:
    """Ide kerul a config, ha a program mappaja nem irhato (pl. ``Program Files``)."""
    return user_data_dir() / CONFIG_FILENAME


def log_path() -> Path:
    """A log fajl helye. A ``REFRESHSWITCHER_LOG`` env valtozo felulirja."""
    override = os.environ.get("REFRESHSWITCHER_LOG")
    if override:
        return Path(override).expanduser().resolve()
    return app_dir() / LOG_FILENAME
