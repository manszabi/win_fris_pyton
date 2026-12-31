"""Leallitasi keres: hamis ``kernel32``-vel mindenhol, valodival csak Windowson."""

from __future__ import annotations

import subprocess
import sys
import threading

import pytest

from refreshswitcher import single_instance, stopsignal
from refreshswitcher.stopsignal import StopListener, StopOutcome


class FakeKernel32:
    """Nevesitett objektumok: ``letezik`` a kivant nevek -> hibakod (0 = megnyithato)."""

    def __init__(self) -> None:
        self.objects: dict[str, int] = {}
        self.last_error = 0
        self.signalled: list[str] = []
        self.handles: dict[int, str] = {}
        self.closed: list[int] = []
        #: A peldany ennyi megnyitasi kiserlet utan lep ki a jelzes utan.
        self.exits_after = 3

    def _open(self, name):
        if name in self.signalled:
            self.exits_after -= 1
            if self.exits_after < 0:
                self.objects.pop(name, None)
        error = self.objects.get(name, stopsignal.ERROR_FILE_NOT_FOUND)
        self.last_error = error
        if error:
            return None
        handle = len(self.handles) + 1
        self.handles[handle] = name
        return handle

    def OpenEventW(self, access, inherit, name):
        return self._open(name)

    def OpenMutexW(self, access, inherit, name):
        return self._open(name)

    def SetEvent(self, handle):
        self.signalled.append(self.handles[handle])
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


@pytest.fixture
def kernel32(monkeypatch):
    fake = FakeKernel32()
    monkeypatch.setattr(stopsignal, "_kernel32", lambda: fake)
    monkeypatch.setattr(stopsignal, "_last_error", lambda: fake.last_error)
    monkeypatch.setattr(stopsignal, "_POLL_SECONDS", 0.0)
    monkeypatch.setattr(stopsignal, "_STARTUP_GRACE_SECONDS", 0.05)
    return fake


def test_running_instance_is_signalled_and_awaited(kernel32):
    kernel32.objects[stopsignal.STOP_EVENT_NAME] = 0
    assert stopsignal.request_stop(5.0) is StopOutcome.STOPPED
    assert kernel32.signalled == [stopsignal.STOP_EVENT_NAME]
    assert sorted(kernel32.closed) == sorted(kernel32.handles), "minden megnyitott handle-t le kell zarni"


def test_nothing_running(kernel32):
    assert stopsignal.request_stop(5.0) is StopOutcome.NOT_RUNNING


def test_older_version_without_the_event_is_recognised(kernel32):
    """A 2.1-es valtozat mutexe mar megvan, az esemeny viszont meg nem letezik."""
    kernel32.objects[single_instance.MUTEX_NAME] = 0
    assert stopsignal.request_stop(5.0) is StopOutcome.NO_RESPONSE


def test_an_instance_that_is_just_starting_is_not_killed(kernel32, monkeypatch):
    """A mutex mar megvan, az esemeny csak egy pillanat mulva: ez nem regi valtozat."""
    monkeypatch.setattr(stopsignal, "_STARTUP_GRACE_SECONDS", 30.0)
    kernel32.objects[single_instance.MUTEX_NAME] = 0
    original, attempts = kernel32.OpenEventW, []

    def _appears_later(access, inherit, name):
        attempts.append(name)
        if len(attempts) == 3:
            kernel32.objects[name] = 0
        return original(access, inherit, name)

    monkeypatch.setattr(kernel32, "OpenEventW", _appears_later)
    assert stopsignal.request_stop(5.0) is StopOutcome.STOPPED


def test_elevated_instance_is_not_mistaken_for_a_stopped_one(kernel32):
    kernel32.objects[stopsignal.STOP_EVENT_NAME] = stopsignal.ERROR_ACCESS_DENIED
    assert stopsignal.request_stop(5.0) is StopOutcome.ACCESS_DENIED


def test_instance_that_ignores_the_signal_times_out(kernel32):
    kernel32.objects[stopsignal.STOP_EVENT_NAME] = 0
    kernel32.exits_after = 10**9
    assert stopsignal.request_stop(0.05) is StopOutcome.NO_RESPONSE


def test_instance_running_sees_an_elevated_mutex(kernel32):
    assert stopsignal.instance_running() is False
    kernel32.objects[single_instance.MUTEX_NAME] = stopsignal.ERROR_ACCESS_DENIED
    assert stopsignal.instance_running() is True


def test_wait_until_running_gives_up(kernel32):
    assert stopsignal.wait_until_running(0.05) is False
    kernel32.objects[single_instance.MUTEX_NAME] = 0
    assert stopsignal.wait_until_running(5.0) is True


@pytest.mark.skipif(sys.platform == "win32", reason="Windowson valodi esemenyek vannak")
def test_everything_is_harmless_off_windows():
    assert stopsignal.request_stop(5.0) is StopOutcome.NOT_RUNNING
    assert stopsignal.instance_running() is None
    assert stopsignal.wait_until_running(5.0) is None
    assert StopListener(lambda: None).start() is False


@pytest.mark.skipif(sys.platform != "win32", reason="valodi Windows-esemenyek")
class TestRealEvents:
    def test_listener_is_called_when_signalled(self):
        called = threading.Event()
        assert StopListener(called.set).start() is True
        # Sajat magunktol kerjuk: a jelzes megerkezik, de a folyamat (es vele
        # az esemeny) nem szunik meg, tehat a varakozas letelik.
        assert stopsignal.request_stop(0.3) is StopOutcome.NO_RESPONSE
        assert called.wait(5), "a leallitasi keres nem ert celba"

    def test_stopping_another_process(self):
        """Ket kulon folyamat: a kilepes utan eltunik az esemeny is."""
        code = (
            "import sys, threading\n"
            "from refreshswitcher import stopsignal\n"
            "stopsignal.STOP_EVENT_NAME = sys.argv[1]\n"
            "done = threading.Event()\n"
            "assert stopsignal.StopListener(done.set).start()\n"
            "print('kesz', flush=True)\n"
            "sys.exit(7 if done.wait(30) else 1)\n"
        )
        with subprocess.Popen(
            [sys.executable, "-c", code, stopsignal.STOP_EVENT_NAME], stdout=subprocess.PIPE, text=True
        ) as process:
            assert process.stdout.readline().strip() == "kesz"
            assert stopsignal.request_stop(20.0) is StopOutcome.STOPPED
            assert process.wait(10) == 7
        assert stopsignal.request_stop(5.0) is StopOutcome.NOT_RUNNING

    def test_mutex_tells_whether_an_instance_is_running(self):
        pytest.importorskip("win32event")
        assert stopsignal.instance_running() is False
        with single_instance.SingleInstance() as guard:
            assert guard.acquired
            assert stopsignal.instance_running() is True
        assert stopsignal.instance_running() is False
