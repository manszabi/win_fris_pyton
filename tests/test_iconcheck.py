"""Kint van-e az ikon a talcan? A pystray win32 moduljanak hamis valtozataval."""

from __future__ import annotations

import os
import types

import pytest

os.environ.setdefault("PYSTRAY_BACKEND", "dummy")

pytest.importorskip("pystray", reason="a pystray nincs telepitve")

from refreshswitcher.iconcheck import is_on_tray


class _ShellNotifyIcon:
    """Mint egy ctypes-fuggveny; a visszateresi erteket itt is csak az ``errcheck`` latja."""

    def __init__(self, answer: int) -> None:
        self.answer = answer
        self.errcheck = None

    def __call__(self, *arguments):
        if self.errcheck is not None:
            self.errcheck(self.answer, self, arguments)


class _Icon:
    def __init__(self, win32, hwnd=1234) -> None:
        self._win32 = win32
        self._hwnd = hwnd

    def _update_title(self) -> None:
        self._win32.Shell_NotifyIcon(1, "NIM_MODIFY")


@pytest.fixture
def make_icon(monkeypatch):
    import pystray._util

    def _make(answer, **kwargs):
        win32 = types.SimpleNamespace(Shell_NotifyIcon=_ShellNotifyIcon(answer))
        monkeypatch.setattr(pystray._util, "win32", win32, raising=False)
        return _Icon(win32, **kwargs)

    return _make


def test_known_icon(make_icon):
    assert is_on_tray(make_icon(1)) is True


def test_icon_the_taskbar_does_not_know(make_icon):
    assert is_on_tray(make_icon(0)) is False


def test_window_not_created_yet(make_icon):
    assert is_on_tray(make_icon(1, hwnd=None)) is None


def test_unknown_pystray_internals_are_tolerated(make_icon):
    make_icon(1)
    assert is_on_tray(object()) is None


def test_failing_update_is_not_mistaken_for_a_missing_icon(make_icon):
    icon = make_icon(1)
    icon._update_title = lambda: (_ for _ in ()).throw(ValueError("string too long"))
    assert is_on_tray(icon) is None
